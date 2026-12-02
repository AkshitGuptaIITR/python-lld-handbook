from enum import StrEnum, auto
from datetime import datetime
from dataclasses import dataclass, field
from uuid import uuid4
from abc import ABC, abstractmethod


class VehicleType(StrEnum):
    TWO_WHEELER: str = auto()
    COMPACT_CAR: str = auto()
    LARGE_CAR: str = auto()


@dataclass(frozen=True, slots=True)
class VehicleTypeMapping:
    mapping = {
        VehicleType.TWO_WHEELER: (
            VehicleType.COMPACT_CAR,
            VehicleType.LARGE_CAR,
        ),
        VehicleType.COMPACT_CAR: (VehicleType.LARGE_CAR),
        VehicleType.LARGE_CAR: (),
    }


@dataclass(slots=True)
class Slot:
    id: str = uuid4()
    vehicle_type: VehicleType
    booked: bool = False

    def book_slot(self) -> None:
        if self.booked:
            raise ValueError("Selected slot is already booked")

        self.booked = True


@dataclass(frozen=True, slots=True)
class Vehicle:
    vehicle_type: VehicleType
    start_time: int = field(default_factory=datetime.now)
    registration_number: str
    slot_id: str


@dataclass(frozen=True, slots=True)
class Floor:
    floor_name: str
    slots: list[Slot]
    floor_level: int = 0

    @property
    def total_capacity(self) -> int:
        return len(self.slots)

    @property
    def available_slots(self) -> list[Slot]:
        return [s for s in self.slots if not s.booked]

    @property
    def total_available_slots(self) -> int:
        return len(self.available_slots)


class SlotSelectionStrategy(ABC):
    @abstractmethod
    def get_slot(self, floors, vehicle_type) -> Slot: ...


class DefaultSlotSelectionStrategy(SlotSelectionStrategy):
    def get_slot_for_floor(
        self, floor: Floor, vehicle_type: VehicleType
    ) -> Slot | None:
        fall_back_slots = VehicleTypeMapping.mapping[VehicleType]
        ans = None
        for slot in floor.slots:
            if slot.booked:
                continue

            if vehicle_type == slot.vehicle_type:
                return slot

            if slot.vehicle_type in fall_back_slots:
                ans = slot

        return ans

    def get_slot(self, floors: list[Floor], vehicle_type: VehicleType) -> Slot:
        for floor in floors:
            slot = self.get_slot_for_floor(floor=floor, vehicle_type=vehicle_type)
            if slot:
                return slot

        raise ValueError("There are no appropriate slots available.")


class CalculationStrategy(ABC):
    @abstractmethod
    def calculate(
        self, start_time: int, end_time: int, vehicle_type: VehicleType
    ) -> int: ...


class DefaultCalculationStrategy(CalculationStrategy):
    def calculate(self, start_time, end_time, vehicle_type):
        if vehicle_type == VehicleType.TWO_WHEELER:
            return 30
        elif vehicle_type == VehicleType.COMPACT_CAR:
            return 40
        else:
            return 60


class ParkingSlot:
    def __init__(self, *, name: str, floors: list[Floor]):
        self.name = name
        if not floors:
            raise ValueError("There should be at least one floor.")

        levels = set()
        for f in floors:
            if f.floor_level in levels:
                raise ValueError("Floor level cannot be repeated.")
            levels.add(f.floor_level)

        self._floors: list[Floor] = floors
        self._vehicles: dict = {}

    @property
    def floors(self) -> list[Floor]:
        return self._floors

    @property
    def total_capacity(self) -> int:
        return sum([f.total_capacity for f in self._floors])

    @property
    def total_available_slots(self) -> int:
        return sum([f.total_available_slots for f in self._floors])

    def is_vehicle_registered(self, registration_number) -> bool:
        return registration_number in self._vehicles

    # def _check_registration_number(self, registration_number: str) -> None:

    def add_floor(self, floor: Floor) -> Floor:
        if floor.floor_level in [f.floor_level for f in self._floors]:
            raise ValueError("There already exists a floor at this level")

        self._floors.append(floor)

    def park_vehicle(
        self,
        *,
        vehicle_type: VehicleType,
        registration_number: str,
        slot_selection_strategy: SlotSelectionStrategy = DefaultSlotSelectionStrategy,
    ) -> Vehicle:
        registration_number = registration_number.strip().lower()

        if not registration_number:
            raise ValueError("Every vehicle should have a registration number")

        if self.is_vehicle_registered(registration_number):
            raise ValueError("Registration number cannot be duplicate for a car.")

        slot = slot_selection_strategy.get_slot(self.floors, vehicle_type)
        slot.book_slot()

        vehicle = Vehicle(
            vehicle_type=vehicle_type,
            registration_number=registration_number,
            slot_id=slot.id,
        )

        self._vehicles[registration_number] = vehicle

        return vehicle

    def remove_from_parking(
        self, registration_number: str, calculation_strategy: CalculationStrategy
    ) -> int:
        registration_number = registration_number.strip().lower()

        if not registration_number:
            raise ValueError("Every vehicle should have a registration number")

        if not self.is_vehicle_registered(registration_number):
            raise ValueError("Invalid registration number provided by the user.")

        vehicle: Vehicle = self._vehicles[registration_number]

        self._vehicles.popitem(registration_number)

        return calculation_strategy.calculate(vehicle_type=vehicle.vehicle_type)
