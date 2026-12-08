# Parking Lot LLD — Code & Interview Design Review

**Target File:** [`practice/parking_lot/design.py`](./design.py)  
**Verdict:** Good initial structural intuition (splitting domain models from selection & pricing strategies), **but the file currently crashes on import** and has **11+ runtime/logic bugs**, **missing slot release on exit**, and several **SOLID / domain-modeling gaps** that an LLD interviewer will flag immediately.

---

## 1. Understanding What `design.py` Currently Does

At a high level, your design models a multi-floor parking lot using four building blocks:

1. **Enums & Compatibility Rules (`VehicleType`, `VehicleTypeMapping`)**
   - `VehicleType` defines three vehicle sizes: `TWO_WHEELER`, `COMPACT_CAR`, and `LARGE_CAR`.
   - `VehicleTypeMapping` defines which larger spot types a smaller vehicle is allowed to fall back to (e.g., a two-wheeler can park in a compact or large car slot).
2. **Domain Models (`Slot`, `Vehicle`, `Floor`)**
   - `Slot` represents an individual parking spot with an `id`, `vehicle_type`, and `booked` flag.
   - `Floor` aggregates a `list[Slot]` at a `floor_level` and exposes computed properties (`total_capacity`, `available_slots`, `total_available_slots`).
   - `Vehicle` acts as both the vehicle identity (`registration_number`, `vehicle_type`) and the active parking record (`start_time`, `slot_id`).
3. **Pluggable Strategies (`SlotSelectionStrategy`, `CalculationStrategy`)**
   - `SlotSelectionStrategy` abstracts *how* an open slot is chosen across floors; `DefaultSlotSelectionStrategy` iterates floor-by-floor looking for an exact match first, or a fallback match.
   - `CalculationStrategy` abstracts *how* the parking fee is computed; `DefaultCalculationStrategy` returns a flat fee per vehicle type.
4. **System Orchestrator (`ParkingSlot`)**
   - Despite its name, `ParkingSlot` is actually the top-level **Parking Lot** service. It validates floor uniqueness, tracks active parked vehicles in `_vehicles`, orchestrates `park_vehicle`, and handles exit via `remove_from_parking`.

```mermaid
flowchart LR
    A["park_vehicle(type, reg_no, selection_strategy)"] --> B["Normalize & check duplicate reg_no"]
    B --> C["selection_strategy.get_slot(floors, type)"]
    C --> D["slot.book_slot()"]
    D --> E["Create Vehicle(slot_id, start_time) & store in _vehicles"]

    F["remove_from_parking(reg_no, calculation_strategy)"] --> G["Normalize & lookup _vehicles"]
    G --> H["Remove from _vehicles (BUG: Slot never unbooked)"]
    H --> I["calculation_strategy.calculate(...)"]
```

---

## 2. Critical Bugs & Runtime Failures

Before discussing architecture in an interview, your code **must compile and run cleanly**. Below is every bug found in [`design.py`](./design.py), ordered by severity.

### A. Crashes at Import Time (Class Definition Errors)

1. **Dataclass field ordering error in `Slot` (Lines 26–30)**
   ```python
   @dataclass(slots=True)
   class Slot:
       id: str = uuid4()          # Has a default!
       vehicle_type: VehicleType  # No default -> TypeError on import!
       booked: bool = False
   ```
   - **What happens:** Running `design.py` immediately raises `TypeError: non-default argument 'vehicle_type' follows default argument`.
   - **Fix:** Place required fields (`vehicle_type`) before fields with defaults (`id`, `booked`).

2. **Shared `uuid4()` evaluated once at class definition + wrong return type (Line 28)**
   - **What happens:** Even after reordering fields, `id: str = uuid4()` executes `uuid4()` **once** when Python loads the `Slot` class—so **every `Slot` instance would share the exact same `id`**. Also, `uuid4()` returns a `uuid.UUID` object, not a `str`.
   - **Fix:**
     ```python
     id: str = field(default_factory=lambda: str(uuid4()))
     ```

3. **Dataclass field ordering error + type mismatch in `Vehicle` (Lines 39–44)**
   ```python
   @dataclass(frozen=True, slots=True)
   class Vehicle:
       vehicle_type: VehicleType
       start_time: int = field(default_factory=datetime.now)  # Default before non-default!
       registration_number: str
       slot_id: str
   ```
   - **What happens:** Same `TypeError: non-default argument 'registration_number' follows default argument`. Additionally, `start_time` is annotated as `int`, but `datetime.now()` returns a `datetime` object.
   - **Fix:** Move required fields first and type `start_time: datetime = field(default_factory=datetime.now)` (or separate `Ticket`, see Section 4).

---

### B. Guaranteed Runtime Crashes During Execution

4. **`KeyError` in `DefaultSlotSelectionStrategy.get_slot_for_floor` (Line 75)**
   ```python
   fall_back_slots = VehicleTypeMapping.mapping[VehicleType]
   ```
   - **What happens:** It indexes the dict with the **enum class** `VehicleType` instead of the **parameter** `vehicle_type`. Every call to `park_vehicle()` crashes with `KeyError`.
   - **Fix:** `VehicleTypeMapping.mapping[vehicle_type]`.

5. **Missing trailing comma in `VehicleTypeMapping` (Line 21)**
   ```python
   VehicleType.COMPACT_CAR: (VehicleType.LARGE_CAR),
   ```
   - **What happens:** Without a trailing comma, `(VehicleType.LARGE_CAR)` is **not a tuple**—it evaluates to the string-enum value `VehicleType.LARGE_CAR` (`"large_car"`). Because `StrEnum` inherits from `str`, `slot.vehicle_type in fall_back_slots` (Line 84) performs a **substring check** (`"two_wheeler" in "large_car"`). If you ever add `"car"` and `"large_car"`, `"car" in "large_car"` would wrongly evaluate to `True`!
   - **Fix:** Always add a trailing comma: `(VehicleType.LARGE_CAR,)`.

6. **Strategy class passed as default instead of an instance (Lines 158 & 168)**
   ```python
   def park_vehicle(
       self,
       *,
       vehicle_type: VehicleType,
       registration_number: str,
       slot_selection_strategy: SlotSelectionStrategy = DefaultSlotSelectionStrategy,
   ) -> Vehicle:
       ...
       slot = slot_selection_strategy.get_slot(self.floors, vehicle_type)
   ```
   - **What happens:** `DefaultSlotSelectionStrategy` is a **class**, not an instance. Calling `.get_slot(self.floors, vehicle_type)` on the class passes `self.floors` as `self`, `vehicle_type` as `floors`, and misses `vehicle_type` -> `TypeError`.
   - **Fix:** Default to `None` and resolve to `self._slot_selection_strategy` (or instantiate `DefaultSlotSelectionStrategy()`). Never use mutable/class objects directly if state could leak across calls.

7. **`dict.popitem()` called with an argument in `remove_from_parking` (Line 194)**
   ```python
   self._vehicles.popitem(registration_number)
   ```
   - **What happens:** `dict.popitem()` takes **zero** arguments (it removes the last inserted item). This crashes with `TypeError: dict.popitem() takes no arguments (1 given)`.
   - **Fix:** `self._vehicles.pop(registration_number)`.

8. **Wrong signature in `calculation_strategy.calculate(...)` call (Line 196)**
   ```python
   return calculation_strategy.calculate(vehicle_type=vehicle.vehicle_type)
   ```
   - **What happens:** `CalculationStrategy.calculate` requires `(self, start_time, end_time, vehicle_type)`. Omitting `start_time` and `end_time` raises `TypeError`.
   - **Fix:** Pass `start_time=vehicle.start_time, end_time=datetime.now(), vehicle_type=vehicle.vehicle_type` (with consistent `datetime` types).

---

### C. Logic & State Bugs (Silent Wrong Behavior)

9. **Parked slots are NEVER released on exit (Critical Domain Bug)**
   - **Where:** `Slot` (Lines 27–36) has `book_slot()`, **but no `release_slot()` / `unbook_slot()`**. And `remove_from_parking()` (Lines 181–196) pops the vehicle from `_vehicles` **without freeing its slot**.
   - **Impact:** Once every slot has been used once, `slot.booked` remains `True` forever and the parking lot becomes permanently full even when empty.

10. **Fallback slot selection can waste larger spots (Lines 84–85)**
    ```python
    if slot.vehicle_type in fall_back_slots:
        ans = slot
    ```
    - **What happens:** For a `TWO_WHEELER`, `fall_back_slots` is `(COMPACT_CAR, LARGE_CAR)`. If a floor lists `[COMPACT_CAR, LARGE_CAR]` in that order, the loop first sets `ans = COMPACT_CAR` and then **overwrites** `ans = LARGE_CAR`, giving a bike a large car spot even though a compact spot was open!
    - **Fix:** Track the **best** (smallest) fallback priority matching the order in `fall_back_slots`, or search exact match first, then fallback types in preference order.

11. **Inconsistent normalization & lying return type**
    - `is_vehicle_registered(self, registration_number)` (Line 142) does **not** `.strip().lower()` the input, whereas `park_vehicle` (Line 160) and `remove_from_parking` (Line 184) do. External callers checking `lot.is_vehicle_registered("KA-01-1234")` will get a false `False`.
    - `add_floor(self, floor: Floor) -> Floor` (Line 147) declares return type `Floor` but has no `return` statement (returns `None`).

---

## 3. SOLID Principles Audit

| Principle | Status | Findings in `design.py` |
| :--- | :--- | :--- |
| **S — Single Responsibility** | **Violated** | • `Vehicle` holds both vehicle identity (`registration_number`, `vehicle_type`) and parking session state (`start_time`, `slot_id`).<br>• `ParkingSlot` (really `ParkingLot`) manages floors, active vehicles, input normalization, and exit billing coordination.<br>• `VehicleTypeMapping` uses `@dataclass` without typed fields—it is an empty dataclass acting as a namespace for a global dict. |
| **O — Open / Closed** | **Violated** | • `DefaultCalculationStrategy.calculate` (Lines 106–112) uses `if / elif / else`. Adding `VehicleType.ELECTRIC_CAR` silently falls into `else: return 60` instead of failing loudly or looking up a configurable rate map.<br>• `DefaultSlotSelectionStrategy` hardcodes `VehicleTypeMapping.mapping`, coupling selection logic to a static global table. |
| **L — Liskov Substitution** | **Weak** | • `SlotSelectionStrategy.get_slot` lacks parameter annotations (`floors`, `vehicle_type`) and leaves the "no slot found" contract ambiguous.<br>• `DefaultCalculationStrategy.calculate` ignores `start_time` and `end_time` and omits type hints. |
| **I — Interface Segregation** | **Mostly Good** | • Keeping `SlotSelectionStrategy` and `CalculationStrategy` as two separate single-method interfaces is a **strong point**—pricing and spot allocation are cleanly decoupled.<br>• However, passing raw primitives `(start_time, end_time, vehicle_type)` to `calculate` will cause signature churn if future pricing needs `floor_level` or `is_ev`. Passing a `ParkingTicket` (or `PricingContext`) keeps the interface stable. |
| **D — Dependency Inversion** | **Violated** | • `park_vehicle` defaults to the concrete class `DefaultSlotSelectionStrategy` (Line 158).<br>• `remove_from_parking` forces the caller to supply a `CalculationStrategy` on every call instead of injecting default abstractions into `ParkingLot.__init__`. |

---

## 4. Deeper Design & Pythonic Improvements (Interview Level-Up)

If an interviewer reviews this code, here are the exact design improvements they will look for:

### 1. Fix Naming: `ParkingSlot` -> `ParkingLot`
Calling the top-level manager `ParkingSlot` when you already have `Slot` causes immediate confusion. Name the orchestrator **`ParkingLot`**.

### 2. Introduce a `ParkingTicket` Domain Model
Separate **who is parking** (`Vehicle`) from **the parking session** (`ParkingTicket`):
- **`Vehicle`** *(frozen dataclass)*: `registration_number: str`, `vehicle_type: VehicleType` (normalize `registration_number` in `__post_init__` via `object.__setattr__`).
- **`ParkingTicket`** *(dataclass)*: `ticket_id: str`, `vehicle: Vehicle`, `slot_id: str`, `floor_level: int`, `entry_time: datetime`, `exit_time: datetime | None = None`.

**Why interviewers love this:**
- A `Vehicle` can exist before entering the lot.
- You can return a `ParkingTicket` from `park()` and accept `ticket` (or `registration_number`) at `exit()`.
- `Ticket` naturally holds `entry_time` and `exit_time` for audit logs/receipts and decouples `Vehicle` from slot internals.

### 3. Maintain an $O(1)$ Slot Lookup Index
Right now, if you want to unbook `vehicle.slot_id` on exit, you have to loop over every `Floor` and every `Slot` ($O(F \times S)$).
- Store `self._slots_by_id: dict[str, Slot]` inside `ParkingLot` (populated on `__init__` and `add_floor`, checking for duplicate slot IDs).
- On exit, releasing the slot is `self._slots_by_id[ticket.slot_id].release()` in **$O(1)$ time**.

### 4. Fix Encapsulation Leaks & Validation Gaps
- `ParkingLot.floors` (Line 132) returns the internal mutable `self._floors` list! Anyone can run `lot.floors.append(duplicate_floor)` and bypass `add_floor()` validation. Return `tuple(self._floors)` (or `Sequence[Floor]`).
- Validate `Floor` invariants (e.g., non-empty `floor_name`, no duplicate `slot.id` within a floor).
- Replace generic `ValueError` everywhere with **domain exceptions**:
  - `ParkingLotError(Exception)` (base)
  - `ParkingFullError(ParkingLotError)`
  - `DuplicateVehicleError(ParkingLotError)`
  - `VehicleNotParkedError(ParkingLotError)`
  - `InvalidConfigurationError(ParkingLotError)`

### 5. Use `Protocol` (PEP 544) & Constructor Dependency Injection
In Python, using `typing.Protocol` for `SlotSelectionStrategy` and `FeeCalculationStrategy` (with `__call__` or a clear method) lets callers pass either a class instance **or** a simple function/lambda in unit tests without inheriting from an `ABC`.
Inject both strategies into `ParkingLot.__init__`:
```python
class ParkingLot:
    def __init__(
        self,
        *,
        name: str,
        floors: Sequence[Floor],
        slot_selection_strategy: SlotSelectionStrategy | None = None,
        fee_calculation_strategy: FeeCalculationStrategy | None = None,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None: ...
```
> **Pro Interview Tip — Inject `clock`:** Notice `clock: Callable[[], datetime] = datetime.now`. In `pytest`, passing a fake clock lets you test hourly/minute pricing deterministically without `time.sleep()` or monkeypatching!

### 6. Model Exact Integer Currency & Real Duration Pricing
- Use integer minor units (e.g., `fee_paise: int` or `fee_cents: int`) instead of ambiguous raw ints or floats to avoid floating-point drift.
- Replace the `if/elif/else` in `DefaultCalculationStrategy` with a table lookup (`dict[VehicleType, int]`) so missing rates fail explicitly (`KeyError` / config check) instead of silently charging `60`.
- Actually use `entry_time` and `exit_time` (e.g., `HourlyRateStrategy` charging `ceil(hours) * rate_per_hour`, with minimum 1 hour).

---

## 5. Target Architecture (Clean Reference Diagram)

Use this structure when refactoring [`design.py`](./design.py):

```mermaid
classDiagram
    class VehicleType {
        <<StrEnum>>
        TWO_WHEELER
        COMPACT_CAR
        LARGE_CAR
    }

    class Vehicle {
        <<frozen dataclass>>
        +str registration_number
        +VehicleType vehicle_type
    }

    class Slot {
        <<dataclass>>
        +str id
        +VehicleType vehicle_type
        +bool is_booked
        +book() None
        +release() None
    }

    class Floor {
        <<dataclass>>
        +str floor_name
        +int floor_level
        +tuple~Slot, ...~ slots
        +available_slots() list~Slot~
    }

    class ParkingTicket {
        <<dataclass>>
        +str ticket_id
        +Vehicle vehicle
        +str slot_id
        +datetime entry_time
        +datetime | None exit_time
    }

    class SlotSelectionStrategy {
        <<Protocol>>
        +select_slot(floors: Sequence~Floor~, vehicle_type: VehicleType) Slot | None
    }

    class FeeCalculationStrategy {
        <<Protocol>>
        +calculate(ticket: ParkingTicket, exit_time: datetime) int
    }

    class ParkingLot {
        -str _name
        -list~Floor~ _floors
        -dict~str, Slot~ _slots_by_id
        -dict~str, ParkingTicket~ _active_tickets
        -SlotSelectionStrategy _selection_strategy
        -FeeCalculationStrategy _fee_strategy
        +park(vehicle: Vehicle) ParkingTicket
        +exit(registration_number: str) tuple~ParkingTicket, int~
        +add_floor(floor: Floor) None
    }

    ParkingLot o-- Floor : manages
    Floor o-- Slot : contains
    ParkingLot --> SlotSelectionStrategy : delegates selection
    ParkingLot --> FeeCalculationStrategy : delegates billing
    ParkingLot ..> ParkingTicket : issues & closes
    ParkingTicket --> Vehicle : references
```

---

## 6. Interview Follow-Up Questions to Prepare For

Once your single-threaded refactored design passes `pytest`, interviewers typically throw 2–3 curveballs:

1. **Pricing Curveball:** *"How would you support flat base fee for the first 2 hours, plus an hourly rate after that, plus a weekend surge multiplier?"*
   - Answer: Add a new `FeeCalculationStrategy` implementation without touching `ParkingLot` (OCP).
2. **Slot Selection Curveball:** *"What if a VIP / EV vehicle must park on the lowest floor nearest the elevator, or two-wheelers should NEVER take `LARGE_CAR` spots during peak hours?"*
   - Answer: Swap `SlotSelectionStrategy` at runtime or inject a configurable `compatibility_rules: Mapping[VehicleType, tuple[VehicleType, ...]]` into the strategy rather than hardcoding a global dict.
3. **Concurrency Curveball:** *"Two cars enter Gate A and Gate B at the exact same millisecond when only 1 compact slot remains. What happens?"*
   - Answer: Currently `select_slot()` and `slot.book()` are separate steps (TOCTOU race condition). Wrap slot selection + booking + ticket registration inside a `threading.Lock` (or per-floor lock for finer granularity) so allocation and booking are atomic.
4. **Display Board / Observability:** *"How do you show available spots per `VehicleType` on each floor without scanning every slot on every query?"*
   - Answer: Maintain per-floor counters `dict[VehicleType, int]` updated on `book()` / `release()` for $O(1)$ availability reads.

---

## 7. Refactoring & Testing Checklist

Before moving to the next LLD problem, verify these in `design.py` and a `test_design.py` suite:

- [ ] `design.py` imports cleanly with zero dataclass ordering or default-value bugs.
- [ ] Every `Slot` gets a unique `str` UUID (`default_factory=lambda: str(uuid4())`).
- [ ] Exiting a vehicle **releases its `Slot`**, allowing another vehicle to book the freed slot afterward.
- [ ] Fallback selection chooses the **smallest compatible slot** first (e.g., `TWO_WHEELER` picks `TWO_WHEELER` -> `COMPACT_CAR` -> `LARGE_CAR`, never skipping `COMPACT_CAR` for `LARGE_CAR`).
- [ ] `ParkingLot` (renamed from `ParkingSlot`) injects `SlotSelectionStrategy`, `FeeCalculationStrategy`, and `clock` in `__init__`.
- [ ] Custom domain exceptions (`ParkingFullError`, `DuplicateVehicleError`, `VehicleNotParkedError`) are raised and asserted in `pytest`.
- [ ] `pytest` covers: exact match, fallback ordering, full lot, duplicate plate (case/whitespace variants), exit + re-park in freed slot, and deterministic time-based fee calculation.
