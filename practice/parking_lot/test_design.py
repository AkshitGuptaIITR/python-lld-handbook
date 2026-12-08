from datetime import datetime, timedelta
import pytest

from practice.parking_lot.design import (
    DuplicateVehicleError,
    FlatFeeStrategy,
    Floor,
    HourlyFeeStrategy,
    InvalidConfigurationError,
    ParkingFullError,
    ParkingLot,
    Slot,
    VehicleNotParkedError,
    VehicleType,
)


class FakeClock:
    """Deterministic clock for testing time-based fee calculation."""

    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: int) -> None:
        self.current += timedelta(**kwargs)


def test_slots_receive_unique_ids() -> None:
    s1 = Slot(vehicle_type=VehicleType.TWO_WHEELER)
    s2 = Slot(vehicle_type=VehicleType.TWO_WHEELER)
    assert s1.id != s2.id
    assert isinstance(s1.id, str)


def test_fallback_prefers_smallest_compatible_slot_regardless_of_order() -> None:
    compact_slot = Slot(id="C1", vehicle_type=VehicleType.COMPACT_CAR)
    large_slot = Slot(id="L1", vehicle_type=VehicleType.LARGE_CAR)
    # Put COMPACT_CAR before LARGE_CAR to ensure LARGE_CAR does not overwrite COMPACT_CAR.
    floor = Floor(floor_name="G", floor_level=0, slots=[compact_slot, large_slot])
    lot = ParkingLot(name="City Mall", floors=[floor])

    ticket = lot.park_vehicle(
        vehicle_type=VehicleType.TWO_WHEELER,
        registration_number="  KA-01-AB-1234 ",
    )

    assert ticket.slot_id == "C1"
    assert ticket.floor_level == 0
    assert lot.is_vehicle_registered("KA-01-AB-1234")
    assert lot.total_available_slots == 1


def test_exit_releases_slot_and_allows_reparking() -> None:
    clock = FakeClock(datetime(2026, 12, 8, 10, 0, 0))
    slot = Slot(id="S1", vehicle_type=VehicleType.COMPACT_CAR)
    floor = Floor(floor_name="F1", floor_level=1, slots=[slot])
    lot = ParkingLot(name="Tech Park", floors=[floor], clock=clock)

    lot.park_vehicle(
        vehicle_type=VehicleType.COMPACT_CAR,
        registration_number="MH-12-XY-9999",
    )
    assert lot.total_available_slots == 0

    with pytest.raises(ParkingFullError):
        lot.park_vehicle(
            vehicle_type=VehicleType.COMPACT_CAR,
            registration_number="MH-12-XY-0001",
        )

    clock.advance(minutes=45)
    closed_ticket = lot.remove_from_parking("mh-12-xy-9999")

    assert closed_ticket.fee_paise == 4_000
    assert closed_ticket.exit_time == datetime(2026, 12, 8, 10, 45, 0)
    assert not slot.booked
    assert lot.total_available_slots == 1
    assert not lot.is_vehicle_registered("MH-12-XY-9999")

    # Freed slot can be booked by the next vehicle.
    next_ticket = lot.park_vehicle(
        vehicle_type=VehicleType.COMPACT_CAR,
        registration_number="MH-12-XY-0001",
    )
    assert next_ticket.slot_id == "S1"


def test_hourly_fee_strategy_rounds_partial_hours_up() -> None:
    clock = FakeClock(datetime(2026, 12, 8, 9, 0, 0))
    slot = Slot(id="B1", vehicle_type=VehicleType.TWO_WHEELER)
    floor = Floor(floor_name="B1", floor_level=0, slots=[slot])
    hourly = HourlyFeeStrategy(
        hourly_rates_paise={
            VehicleType.TWO_WHEELER: 2_000,
            VehicleType.COMPACT_CAR: 4_000,
            VehicleType.LARGE_CAR: 6_000,
        },
        min_hours=1,
    )
    lot = ParkingLot(
        name="Airport",
        floors=[floor],
        fee_calculation_strategy=hourly,
        clock=clock,
    )

    lot.park_vehicle(
        vehicle_type=VehicleType.TWO_WHEELER,
        registration_number="DL-01-AA-1111",
    )
    # 1 hour and 1 second -> bills for 2 hours.
    clock.advance(hours=1, seconds=1)
    closed_ticket = lot.remove_from_parking("DL-01-AA-1111")

    assert closed_ticket.fee_paise == 4_000


def test_duplicate_vehicle_and_unknown_exit_raise_domain_errors() -> None:
    floor = Floor(
        floor_name="G",
        floor_level=0,
        slots=[
            Slot(id="S1", vehicle_type=VehicleType.LARGE_CAR),
            Slot(id="S2", vehicle_type=VehicleType.LARGE_CAR),
        ],
    )
    lot = ParkingLot(name="Plaza", floors=[floor])

    lot.park_vehicle(
        vehicle_type=VehicleType.LARGE_CAR,
        registration_number="ka-05-zz-1010",
    )

    with pytest.raises(DuplicateVehicleError):
        lot.park_vehicle(
            vehicle_type=VehicleType.LARGE_CAR,
            registration_number=" KA-05-ZZ-1010 ",
        )

    with pytest.raises(VehicleNotParkedError):
        lot.remove_from_parking("UNKNOWN-123")


def test_add_floor_and_configuration_validation() -> None:
    f0 = Floor(
        floor_name="G",
        floor_level=0,
        slots=[Slot(id="G-1", vehicle_type=VehicleType.COMPACT_CAR)],
    )
    lot = ParkingLot(name="Center", floors=[f0])

    # Duplicate floor level rejected.
    with pytest.raises(InvalidConfigurationError):
        lot.add_floor(
            Floor(
                floor_name="G-dup",
                floor_level=0,
                slots=[Slot(id="G-2", vehicle_type=VehicleType.COMPACT_CAR)],
            )
        )

    # Duplicate slot id across floors rejected.
    with pytest.raises(InvalidConfigurationError):
        lot.add_floor(
            Floor(
                floor_name="F1",
                floor_level=1,
                slots=[Slot(id="G-1", vehicle_type=VehicleType.LARGE_CAR)],
            )
        )

    # Valid new floor registers slots for O(1) lookup & release.
    lot.add_floor(
        Floor(
            floor_name="F1",
            floor_level=1,
            slots=[Slot(id="F1-1", vehicle_type=VehicleType.LARGE_CAR)],
        )
    )
    assert lot.total_capacity == 2

    ticket = lot.park_vehicle(
        vehicle_type=VehicleType.LARGE_CAR,
        registration_number="TN-09-CC-2222",
    )
    assert ticket.floor_level == 1
    assert ticket.slot_id == "F1-1"

    closed = lot.remove_from_parking(
        "TN-09-CC-2222",
        fee_calculation_strategy=FlatFeeStrategy(),
    )
    assert closed.fee_paise == 6_000
    assert lot.total_available_slots == 2
