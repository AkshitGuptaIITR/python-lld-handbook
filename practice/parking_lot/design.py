from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum, auto
from typing import Protocol
from uuid import uuid4
import threading

# ---------------------------------------------------------------------------
# 1. Domain Exceptions
# ---------------------------------------------------------------------------
# Replacing generic ValueError with specific domain exceptions lets callers
# (and tests) handle each failure mode explicitly.


class ParkingLotError(Exception):
    """Base exception for all parking lot domain errors."""


class InvalidConfigurationError(ParkingLotError):
    """Raised when lot, floor, slot, or pricing configuration is invalid."""


class ParkingFullError(ParkingLotError):
    """Raised when no compatible slot is available for the requested vehicle."""


class DuplicateVehicleError(ParkingLotError):
    """Raised when trying to park a vehicle that is already inside the lot."""


class VehicleNotParkedError(ParkingLotError):
    """Raised when exiting a vehicle with no active parking ticket."""


class SlotAlreadyBookedError(ParkingLotError):
    """Raised when attempting to book an already occupied slot."""


# ---------------------------------------------------------------------------
# 2. Core Value Types & Domain Models
# ---------------------------------------------------------------------------


class VehicleType(StrEnum):
    TWO_WHEELER = auto()
    COMPACT_CAR = auto()
    LARGE_CAR = auto()


def _normalize_registration_number(registration_number: str) -> str:
    """Normalize license plates in one place so every lookup stays consistent."""
    normalized = registration_number.strip().lower()
    if not normalized:
        raise ValueError("Every vehicle must have a non-empty registration number.")
    return normalized


@dataclass(frozen=True, slots=True)
class Vehicle:
    """Intrinsic identity of a vehicle (decoupled from parking session state)."""

    registration_number: str
    vehicle_type: VehicleType

    def __post_init__(self) -> None:
        # Use object.__setattr__ because this dataclass is frozen.
        # Normalizing here guarantees every Vehicle instance is clean at creation.
        normalized = _normalize_registration_number(self.registration_number)
        object.__setattr__(self, "registration_number", normalized)


@dataclass(slots=True)
class Slot:
    """Represents a single physical parking spot on a floor."""

    # Required fields must come BEFORE fields with defaults in @dataclass.
    vehicle_type: VehicleType
    # default_factory ensures every Slot gets its own unique str UUID.
    id: str = field(default_factory=lambda: str(uuid4()))
    booked: bool = False

    def book_slot(self) -> None:
        if self.booked:
            raise SlotAlreadyBookedError(f"Slot {self.id} is already booked.")
        self.booked = True

    def release_slot(self) -> None:
        if not self.booked:
            raise ParkingLotError(f"Slot {self.id} is not currently booked.")
        self.booked = False


@dataclass(slots=True)
class ParkingTicket:
    """Represents a single parking session linking a Vehicle to a Slot."""

    vehicle: Vehicle
    floor_level: int
    slot_id: str
    entry_time: datetime
    ticket_id: str = field(default_factory=lambda: str(uuid4()))
    exit_time: datetime | None = None
    fee_paise: int | None = None

    def close(self, *, exit_time: datetime, fee_paise: int) -> None:
        if self.exit_time is not None:
            raise ParkingLotError(f"Ticket {self.ticket_id} is already closed.")
        if exit_time < self.entry_time:
            raise ValueError("exit_time cannot be earlier than entry_time.")
        if fee_paise < 0:
            raise ValueError("fee_paise cannot be negative.")

        self.exit_time = exit_time
        self.fee_paise = fee_paise


@dataclass(frozen=True, slots=True)
class Floor:
    """Represents one level in the parking lot containing immutable slot refs."""

    floor_name: str
    slots: Sequence[Slot]
    floor_level: int = 0

    def __post_init__(self) -> None:
        if not self.floor_name.strip():
            raise InvalidConfigurationError("Floor name cannot be empty.")

        # Convert slots to a tuple so external list mutations cannot bypass checks.
        slot_tuple = tuple(self.slots)
        if not slot_tuple:
            raise InvalidConfigurationError("A floor must have at least one slot.")

        seen_ids: set[str] = set()
        for slot in slot_tuple:
            if slot.id in seen_ids:
                raise InvalidConfigurationError(
                    f"Duplicate slot id {slot.id!r} on floor {self.floor_level}."
                )
            seen_ids.add(slot.id)

        object.__setattr__(self, "slots", slot_tuple)

    @property
    def total_capacity(self) -> int:
        return len(self.slots)

    @property
    def available_slots(self) -> list[Slot]:
        return [slot for slot in self.slots if not slot.booked]

    @property
    def total_available_slots(self) -> int:
        # Generator expression avoids allocating an intermediate list.
        return sum(1 for slot in self.slots if not slot.booked)


# ---------------------------------------------------------------------------
# 3. Slot Selection Strategy (Protocol + Configurable Default)
# ---------------------------------------------------------------------------

# Notice the trailing comma on (VehicleType.LARGE_CAR,) — without it, Python
# evaluates parentheses as a plain string rather than a 1-element tuple.
DEFAULT_COMPATIBILITY_MAPPING: Mapping[VehicleType, tuple[VehicleType, ...]] = {
    VehicleType.TWO_WHEELER: (
        VehicleType.COMPACT_CAR,
        VehicleType.LARGE_CAR,
    ),
    VehicleType.COMPACT_CAR: (VehicleType.LARGE_CAR,),
    VehicleType.LARGE_CAR: (),
}


class SlotSelectionStrategy(Protocol):
    """Structural interface (PEP 544) for choosing an open slot."""

    def get_slot(
        self, floors: Sequence[Floor], vehicle_type: VehicleType
    ) -> Slot | None: ...


@dataclass(frozen=True, slots=True)
class DefaultSlotSelectionStrategy:
    """Selects the lowest floor with the smallest compatible available slot."""

    compatibility_mapping: Mapping[VehicleType, tuple[VehicleType, ...]] = field(
        default_factory=lambda: DEFAULT_COMPATIBILITY_MAPPING
    )

    def _get_slot_for_floor(
        self, floor: Floor, vehicle_type: VehicleType
    ) -> Slot | None:
        # Ordered preference: exact match (rank 0), then fallbacks in priority order.
        fallbacks = self.compatibility_mapping.get(vehicle_type, ())
        preferred_types = (vehicle_type, *fallbacks)
        rank_by_type = {v_type: rank for rank, v_type in enumerate(preferred_types)}

        best_slot: Slot | None = None
        best_rank = len(preferred_types)

        for slot in floor.slots:
            if slot.booked:
                continue

            rank = rank_by_type.get(slot.vehicle_type)
            if rank is None:
                continue

            # Exact match (rank 0) cannot be improved upon, so return immediately.
            if rank == 0:
                return slot

            # Only replace best_slot if this slot has a STRICTLY smaller rank.
            # This guarantees TWO_WHEELER prefers COMPACT_CAR over LARGE_CAR
            # regardless of the order slots appear on the floor.
            if rank < best_rank:
                best_slot = slot
                best_rank = rank

        return best_slot

    def get_slot(
        self, floors: Sequence[Floor], vehicle_type: VehicleType
    ) -> Slot | None:
        for floor in floors:
            slot = self._get_slot_for_floor(floor=floor, vehicle_type=vehicle_type)
            if slot is not None:
                return slot
        return None


# ---------------------------------------------------------------------------
# 4. Fee Calculation Strategy (Protocol + Data-Driven Implementations)
# ---------------------------------------------------------------------------


class FeeCalculationStrategy(Protocol):
    """Computes parking fees in integer minor currency units (e.g., paise)."""

    def calculate(self, ticket: ParkingTicket, exit_time: datetime) -> int: ...


DEFAULT_FLAT_RATES_PAISE: Mapping[VehicleType, int] = {
    VehicleType.TWO_WHEELER: 3_000,  # Rs. 30.00
    VehicleType.COMPACT_CAR: 4_000,  # Rs. 40.00
    VehicleType.LARGE_CAR: 6_000,  # Rs. 60.00
}


@dataclass(frozen=True, slots=True)
class FlatFeeStrategy:
    """Flat fee per visit looked up from a rate table (no if/elif chains)."""

    rates_paise: Mapping[VehicleType, int] = field(
        default_factory=lambda: DEFAULT_FLAT_RATES_PAISE
    )

    def __post_init__(self) -> None:
        for v_type, rate in self.rates_paise.items():
            if rate < 0:
                raise InvalidConfigurationError(f"Negative rate {rate} for {v_type}.")

    def calculate(self, ticket: ParkingTicket, exit_time: datetime) -> int:
        if exit_time < ticket.entry_time:
            raise ValueError("exit_time cannot be earlier than entry_time.")

        v_type = ticket.vehicle.vehicle_type
        if v_type not in self.rates_paise:
            # Fail loudly on missing vehicle type config instead of silent fallback.
            raise InvalidConfigurationError(
                f"No flat rate configured for vehicle type {v_type}."
            )
        return self.rates_paise[v_type]


@dataclass(frozen=True, slots=True)
class HourlyFeeStrategy:
    """Duration-based pricing: rounds partial hours up with a minimum charge."""

    hourly_rates_paise: Mapping[VehicleType, int]
    min_hours: int = 1

    def __post_init__(self) -> None:
        if self.min_hours < 0:
            raise InvalidConfigurationError("min_hours cannot be negative.")
        for v_type, rate in self.hourly_rates_paise.items():
            if rate < 0:
                raise InvalidConfigurationError(
                    f"Negative hourly rate {rate} for {v_type}."
                )

    def calculate(self, ticket: ParkingTicket, exit_time: datetime) -> int:
        if exit_time < ticket.entry_time:
            raise ValueError("exit_time cannot be earlier than entry_time.")

        v_type = ticket.vehicle.vehicle_type
        if v_type not in self.hourly_rates_paise:
            raise InvalidConfigurationError(
                f"No hourly rate configured for vehicle type {v_type}."
            )

        elapsed_seconds = int((exit_time - ticket.entry_time).total_seconds())
        # Integer ceiling division avoids floating-point rounding drift.
        billed_hours = (elapsed_seconds + 3599) // 3600
        billed_hours = max(self.min_hours, billed_hours)
        return billed_hours * self.hourly_rates_paise[v_type]


# ---------------------------------------------------------------------------
# 5. ParkingLot Orchestrator (Constructor DI + O(1) Slot & Ticket Lookups)
# ---------------------------------------------------------------------------


class ParkingLot:
    """Coordinates floor inventory, slot booking/release, and ticket lifecycle."""

    def __init__(
        self,
        *,
        name: str,
        floors: Sequence[Floor],
        slot_selection_strategy: SlotSelectionStrategy | None = None,
        fee_calculation_strategy: FeeCalculationStrategy | None = None,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        if not name.strip():
            raise InvalidConfigurationError("Parking lot name cannot be empty.")
        if not floors:
            raise InvalidConfigurationError("There should be at least one floor.")

        self.name = name.strip()
        self._floors: list[Floor] = []
        self._slots_by_id: dict[str, Slot] = {}
        self._floor_by_slot_id: dict[str, int] = {}
        self._active_tickets: dict[str, ParkingTicket] = {}
        self._lock = threading.RLock()

        # Inject concrete defaults as INSTANCES (never classes) when omitted.
        self._slot_selection_strategy: SlotSelectionStrategy = (
            slot_selection_strategy or DefaultSlotSelectionStrategy()
        )
        self._fee_calculation_strategy: FeeCalculationStrategy = (
            fee_calculation_strategy or FlatFeeStrategy()
        )
        self._clock = clock

        for floor in floors:
            self.add_floor(floor)

    @property
    def floors(self) -> Sequence[Floor]:
        # Returning a tuple protects internal _floors from external mutation.
        with self._lock:
            return tuple(self._floors)

    @property
    def total_capacity(self) -> int:
        with self._lock:
            return sum(f.total_capacity for f in self._floors)

    @property
    def total_available_slots(self) -> int:
        with self._lock:
            return sum(f.total_available_slots for f in self._floors)

    def is_vehicle_registered(self, registration_number: str) -> bool:
        normalized = _normalize_registration_number(registration_number)
        with self._lock:
            return normalized in self._active_tickets

    def add_floor(self, floor: Floor) -> None:
        with self._lock:
            if any(f.floor_level == floor.floor_level for f in self._floors):
                raise InvalidConfigurationError(
                    f"Floor level {floor.floor_level} already exists."
                )

            for slot in floor.slots:
                if slot.id in self._slots_by_id:
                    raise InvalidConfigurationError(
                        f"Slot id {slot.id!r} already exists in another floor."
                    )

            # Register floor and O(1) slot indexes atomically under _lock.
            self._floors.append(floor)
            for slot in floor.slots:
                self._slots_by_id[slot.id] = slot
                self._floor_by_slot_id[slot.id] = floor.floor_level

    def park_vehicle(
        self,
        *,
        vehicle_type: VehicleType,
        registration_number: str,
        slot_selection_strategy: SlotSelectionStrategy | None = None,
    ) -> ParkingTicket:
        vehicle = Vehicle(
            registration_number=registration_number,
            vehicle_type=vehicle_type,
        )

        with self._lock:
            if vehicle.registration_number in self._active_tickets:
                raise DuplicateVehicleError(
                    f"Vehicle {vehicle.registration_number!r} is already parked."
                )

            strategy = slot_selection_strategy or self._slot_selection_strategy
            slot = strategy.get_slot(self.floors, vehicle.vehicle_type)
            if slot is None:
                raise ParkingFullError(
                    f"No available slot for vehicle type {vehicle.vehicle_type}."
                )

            slot.book_slot()
            ticket = ParkingTicket(
                vehicle=vehicle,
                floor_level=self._floor_by_slot_id[slot.id],
                slot_id=slot.id,
                entry_time=self._clock(),
            )
            self._active_tickets[vehicle.registration_number] = ticket
            return ticket

    def remove_from_parking(
        self,
        registration_number: str,
        fee_calculation_strategy: FeeCalculationStrategy | None = None,
    ) -> ParkingTicket:
        normalized = _normalize_registration_number(registration_number)
        with self._lock:
            if normalized not in self._active_tickets:
                raise VehicleNotParkedError(
                    f"Vehicle {normalized!r} is not currently parked."
                )

            ticket = self._active_tickets[normalized]
            exit_time = self._clock()
            strategy = fee_calculation_strategy or self._fee_calculation_strategy
            fee_paise = strategy.calculate(ticket=ticket, exit_time=exit_time)

            # Close ticket, release slot in O(1), and remove from active tickets.
            ticket.close(exit_time=exit_time, fee_paise=fee_paise)
            self._slots_by_id[ticket.slot_id].release_slot()
            self._active_tickets.pop(normalized)
            return ticket
