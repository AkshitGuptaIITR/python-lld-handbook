from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from enum import StrEnum, auto
import math
import threading
from uuid import uuid4


class VendingMachineError(Exception):
    """Base exception for all vending machine domain errors."""


class InvalidOperationError(VendingMachineError):
    """Raised when an action is not permitted in the machine's current phase."""


class InsufficientChangeError(VendingMachineError):
    """Raised when the machine cannot assemble exact change for a purchase."""


class UnsupportedDenominationError(VendingMachineError):
    """Raised when a currency denomination is not supported by the machine."""


class InsufficientFundsError(VendingMachineError):
    """Raised when session balance is less than the selected product's price."""


class SlotUnavailableError(VendingMachineError):
    """Raised when a slot code does not exist or has zero stock."""


class CoinType(StrEnum):
    RUPEE_1: str = auto()
    RUPEE_2: str = auto()
    RUPEE_5: str = auto()
    RUPEE_10: str = auto()
    RUPEE_20: str = auto()


COIN_MAPPING: dict[CoinType, int] = {
    CoinType.RUPEE_1: 100,
    CoinType.RUPEE_2: 200,
    CoinType.RUPEE_5: 500,
    CoinType.RUPEE_10: 1000,
    CoinType.RUPEE_20: 2000,
}

DENOMINATIONS_DESC: tuple[tuple[CoinType, int], ...] = tuple(
    sorted(COIN_MAPPING.items(), key=lambda item: item[1], reverse=True)
)


def _normalize_slot_code(slot_code: str) -> str:
    """Normalize slot codes consistently across product creation and lookup."""
    if not isinstance(slot_code, str):
        raise ValueError("Slot code must be a string.")
    return slot_code.strip().upper()


def _validate_int(value: int, field_name: str) -> None:
    """Reject booleans and non-integer values for integer domain fields."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer.")


@dataclass(frozen=True, slots=True)
class DispenseResult:
    product: ProductSlot
    change: dict[CoinType, int]


@dataclass(slots=True)
class ProductSlot:
    product_name: str
    unit_price_paise: int
    stock: int
    slot_code: str
    id: str = field(default_factory=lambda: str(uuid4()))

    def __post_init__(self) -> None:
        if not isinstance(self.product_name, str):
            raise ValueError("Product name must be a string.")
        self.product_name = self.product_name.strip()
        if not self.product_name:
            raise ValueError("Product name cannot be empty.")

        _validate_int(self.unit_price_paise, "Unit price")
        if self.unit_price_paise <= 0:
            raise ValueError("Unit price must be positive.")

        _validate_int(self.stock, "Stock")
        if self.stock < 0:
            raise ValueError("Stock cannot be negative.")

        self.slot_code = _normalize_slot_code(self.slot_code)
        if not self.slot_code:
            raise ValueError("Slot code cannot be empty.")


class Inventory:
    def __init__(self, products: list[ProductSlot]) -> None:
        self._product_slot_mapping: dict[str, ProductSlot] = {}

        for product in products:
            if product.slot_code in self._product_slot_mapping:
                raise ValueError(
                    f"There already exists a slot code: {product.slot_code}"
                )
            self._product_slot_mapping[product.slot_code] = replace(product)

    @property
    def products(self) -> tuple[ProductSlot, ...]:
        return tuple(replace(slot) for slot in self._product_slot_mapping.values())

    @property
    def product_slot_mapping(self) -> dict[str, ProductSlot]:
        return {
            code: replace(slot) for code, slot in self._product_slot_mapping.items()
        }

    def update_stock(self, products: list[ProductSlot]) -> tuple[ProductSlot, ...]:
        if not products:
            raise ValueError("Must provide at least one product to restock.")

        staged: dict[str, ProductSlot] = {}
        for product in products:
            if product.slot_code in staged:
                raise ValueError(
                    f"Duplicate slot code in restock batch: {product.slot_code}"
                )
            staged[product.slot_code] = replace(product)

        self._product_slot_mapping.update(staged)
        return self.products

    def _get_available_slot(self, slot_code: str) -> ProductSlot:
        normalized_code = _normalize_slot_code(slot_code)
        if not normalized_code:
            raise SlotUnavailableError("Slot code cannot be empty.")

        slot = self._product_slot_mapping.get(normalized_code)
        if slot is None:
            raise SlotUnavailableError(
                f"There is no slot with code: {normalized_code}"
            )

        if slot.stock <= 0:
            raise SlotUnavailableError(
                f"Slot {normalized_code} ({slot.product_name}) is out of stock."
            )

        return slot

    def select_slot(self, slot_code: str) -> ProductSlot:
        return replace(self._get_available_slot(slot_code))

    def decrement_stock(self, slot_code: str) -> ProductSlot:
        slot = self._get_available_slot(slot_code)
        slot.stock -= 1
        return replace(slot)

    def has_any_stock(self) -> bool:
        return any(slot.stock > 0 for slot in self._product_slot_mapping.values())


class MoneyChangeAccounting:
    def __init__(self, coins: dict[CoinType, int] | None = None) -> None:
        self._reserve: dict[CoinType, int] = {}
        self._session_coins: dict[CoinType, int] = {}
        if coins:
            self._validate_and_add(target=self._reserve, coins=coins, allow_zero=True)

    @staticmethod
    def _validate_and_add(
        target: dict[CoinType, int],
        coins: dict[CoinType, int],
        *,
        allow_zero: bool = False,
    ) -> None:
        if not coins and not allow_zero:
            raise ValueError("Must provide at least one coin.")

        for coin_type, count in coins.items():
            # Explicit isinstance check avoids StrEnum matching raw str keys in dict lookups.
            if not isinstance(coin_type, CoinType) or coin_type not in COIN_MAPPING:
                raise UnsupportedDenominationError(f"Unsupported coin: {coin_type}")
            _validate_int(count, f"Coin count for {coin_type}")
            if count < 0 or (count == 0 and not allow_zero):
                raise ValueError(f"Invalid coin count {count} for {coin_type}.")

        for coin_type, count in coins.items():
            if count > 0:
                target[coin_type] = target.get(coin_type, 0) + count

    @property
    def reserve_coins(self) -> dict[CoinType, int]:
        return dict(self._reserve)

    @property
    def session_coins(self) -> dict[CoinType, int]:
        return dict(self._session_coins)

    @property
    def session_balance(self) -> int:
        return sum(COIN_MAPPING[c] * count for c, count in self._session_coins.items())

    def insert_session_coins(self, coins: dict[CoinType, int]) -> int:
        self._validate_and_add(target=self._session_coins, coins=coins)
        return self.session_balance

    def refunded_session(self) -> dict[CoinType, int]:
        refunded = dict(self._session_coins)
        self._session_coins.clear()
        return refunded

    @staticmethod
    def _find_exact_change(
        available_counts: dict[CoinType, int],
        change_needed: int,
    ) -> dict[CoinType, int] | None:
        """Find exact change using bounded backtracking (greedy fails with limited coins)."""
        n = len(DENOMINATIONS_DESC)
        values = [val for _, val in DENOMINATIONS_DESC]
        avail = [available_counts.get(ct, 0) for ct, _ in DENOMINATIONS_DESC]

        suffix_max = [0] * (n + 1)
        suffix_gcd = [0] * (n + 1)
        for i in range(n - 1, -1, -1):
            suffix_max[i] = suffix_max[i + 1] + avail[i] * values[i]
            suffix_gcd[i] = (
                math.gcd(suffix_gcd[i + 1], values[i])
                if avail[i] > 0
                else suffix_gcd[i + 1]
            )

        failed: set[tuple[int, int]] = set()

        def backtrack(idx: int, rem: int) -> dict[CoinType, int] | None:
            if rem == 0:
                return {}
            if idx == n or rem > suffix_max[idx]:
                return None
            if suffix_gcd[idx] == 0 or rem % suffix_gcd[idx] != 0:
                return None
            if (idx, rem) in failed:
                return None

            val = values[idx]
            max_take = min(avail[idx], rem // val)
            min_take = max(0, (rem - suffix_max[idx + 1] + val - 1) // val)

            for take in range(max_take, min_take - 1, -1):
                sub = backtrack(idx + 1, rem - take * val)
                if sub is not None:
                    if take > 0:
                        sub[DENOMINATIONS_DESC[idx][0]] = take
                    return sub

            failed.add((idx, rem))
            return None

        return backtrack(0, change_needed)

    def settle_purchase(self, price_paise: int) -> dict[CoinType, int]:
        _validate_int(price_paise, "Price")
        if price_paise <= 0:
            raise ValueError("Price must be positive.")

        change_needed = self.session_balance - price_paise
        if change_needed < 0:
            raise InsufficientFundsError(
                f"Session balance ({self.session_balance} paise) is less than item price ({price_paise} paise)."
            )

        combined: dict[CoinType, int] = dict(self._reserve)
        for coin_type, count in self._session_coins.items():
            combined[coin_type] = combined.get(coin_type, 0) + count

        change_to_return = self._find_exact_change(combined, change_needed)
        if change_to_return is None:
            raise InsufficientChangeError(
                f"Cannot return exact change of {change_needed} paise."
            )

        for coin_type, take in change_to_return.items():
            combined[coin_type] -= take

        # Commit atomically only after exact change is guaranteed
        self._reserve = {c: count for c, count in combined.items() if count > 0}
        self._session_coins.clear()
        return change_to_return

    def load_reserve(self, coins: dict[CoinType, int]) -> dict[CoinType, int]:
        self._validate_and_add(target=self._reserve, coins=coins)
        return self.reserve_coins

    def collect_reserve(self) -> dict[CoinType, int]:
        collected = dict(self._reserve)
        self._reserve.clear()
        return collected


class VendorMachineState(ABC):
    __slots__ = ()

    @property
    @abstractmethod
    def name(self) -> str: ...

    def insert_money(
        self, machine: SmartVendorMachine, coins: dict[CoinType, int]
    ) -> int:
        raise InvalidOperationError(f"Cannot insert money while in {self.name} phase.")

    def select_slot(self, machine: SmartVendorMachine, slot_code: str) -> DispenseResult:
        raise InvalidOperationError(f"Cannot select a slot while in {self.name} phase.")

    def cancel(self, machine: SmartVendorMachine) -> dict[CoinType, int]:
        raise InvalidOperationError(
            f"Cannot cancel transaction while in {self.name} phase."
        )

    def enter_maintenance(self, machine: SmartVendorMachine) -> None:
        raise InvalidOperationError(
            f"Cannot enter maintenance while in {self.name} phase."
        )

    def exit_maintenance(self, machine: SmartVendorMachine) -> None:
        raise InvalidOperationError(
            f"Cannot exit maintenance while in {self.name} phase."
        )

    def restock(
        self, machine: SmartVendorMachine, products: list[ProductSlot]
    ) -> tuple[ProductSlot, ...]:
        raise InvalidOperationError(f"Cannot restock while in {self.name} phase.")

    def load_cash(
        self, machine: SmartVendorMachine, coins: dict[CoinType, int]
    ) -> dict[CoinType, int]:
        raise InvalidOperationError(f"Cannot load cash while in {self.name} phase.")

    def collect_cash(self, machine: SmartVendorMachine) -> dict[CoinType, int]:
        raise InvalidOperationError(f"Cannot collect cash while in {self.name} phase.")


@dataclass(frozen=True, slots=True)
class IdleState(VendorMachineState):
    @property
    def name(self) -> str:
        return "IDLE"

    def insert_money(
        self, machine: SmartVendorMachine, coins: dict[CoinType, int]
    ) -> int:
        total = machine._money_change_accounting.insert_session_coins(coins=coins)
        machine._set_state(new_state=HasMoneyState())
        return total

    def enter_maintenance(self, machine: SmartVendorMachine) -> None:
        machine._set_state(MaintenanceState())


@dataclass(frozen=True, slots=True)
class HasMoneyState(VendorMachineState):
    @property
    def name(self) -> str:
        return "HAS_MONEY"

    def cancel(self, machine: SmartVendorMachine) -> dict[CoinType, int]:
        refunded = machine._money_change_accounting.refunded_session()
        if machine._inventory.has_any_stock():
            machine._set_state(IdleState())
        else:
            machine._set_state(SoldOutState())
        return refunded

    def select_slot(
        self, machine: SmartVendorMachine, slot_code: str
    ) -> DispenseResult:
        slot = machine._inventory.select_slot(slot_code)
        balance = machine._money_change_accounting.session_balance
        if balance < slot.unit_price_paise:
            raise InsufficientFundsError(
                f"Inserted {balance} paise, but {slot.product_name} costs {slot.unit_price_paise} paise."
            )

        change = machine._money_change_accounting.settle_purchase(slot.unit_price_paise)
        dispensed_slot = machine._inventory.decrement_stock(slot_code)

        if machine._inventory.has_any_stock():
            machine._set_state(IdleState())
        else:
            machine._set_state(SoldOutState())

        return DispenseResult(product=dispensed_slot, change=change)

    def insert_money(
        self, machine: SmartVendorMachine, coins: dict[CoinType, int]
    ) -> int:
        return machine._money_change_accounting.insert_session_coins(coins=coins)


@dataclass(frozen=True, slots=True)
class SoldOutState(VendorMachineState):
    @property
    def name(self) -> str:
        return "SOLD_OUT"

    def enter_maintenance(self, machine: SmartVendorMachine) -> None:
        machine._set_state(MaintenanceState())


@dataclass(frozen=True, slots=True)
class MaintenanceState(VendorMachineState):
    @property
    def name(self) -> str:
        return "MAINTENANCE"

    def restock(
        self, machine: SmartVendorMachine, products: list[ProductSlot]
    ) -> tuple[ProductSlot, ...]:
        return machine._inventory.update_stock(products=products)

    def load_cash(
        self, machine: SmartVendorMachine, coins: dict[CoinType, int]
    ) -> dict[CoinType, int]:
        return machine._money_change_accounting.load_reserve(coins)

    def collect_cash(self, machine: SmartVendorMachine) -> dict[CoinType, int]:
        return machine._money_change_accounting.collect_reserve()

    def exit_maintenance(self, machine: SmartVendorMachine) -> None:
        if machine._inventory.has_any_stock():
            machine._set_state(IdleState())
        else:
            machine._set_state(SoldOutState())


class SmartVendorMachine:
    def __init__(
        self,
        inventory: Inventory,
        money_change_accounting: MoneyChangeAccounting,
        state: VendorMachineState | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._inventory: Inventory = inventory
        self._money_change_accounting: MoneyChangeAccounting = money_change_accounting

        has_session_funds = money_change_accounting.session_balance > 0
        has_stock = inventory.has_any_stock()

        if state is None:
            if has_session_funds:
                raise InvalidOperationError(
                    "Cannot initialize machine in default state with an active session balance."
                )
            self._state: VendorMachineState = (
                IdleState() if has_stock else SoldOutState()
            )
        else:
            if isinstance(state, HasMoneyState) and not has_session_funds:
                raise InvalidOperationError(
                    "Cannot start in HAS_MONEY phase with zero session balance."
                )
            if not isinstance(state, HasMoneyState) and has_session_funds:
                raise InvalidOperationError(
                    f"Cannot start in {state.name} phase with an active session balance."
                )
            if isinstance(state, IdleState) and not has_stock:
                raise InvalidOperationError(
                    "Cannot start in IDLE phase when inventory has no stock."
                )
            if isinstance(state, SoldOutState) and has_stock:
                raise InvalidOperationError(
                    "Cannot start in SOLD_OUT phase when inventory has stock."
                )
            self._state = state

    @property
    def state_name(self) -> str:
        with self._lock:
            return self._state.name

    @property
    def session_balance(self) -> int:
        with self._lock:
            return self._money_change_accounting.session_balance

    @property
    def session_coins(self) -> dict[CoinType, int]:
        with self._lock:
            return self._money_change_accounting.session_coins

    @property
    def reserve_coins(self) -> dict[CoinType, int]:
        with self._lock:
            return self._money_change_accounting.reserve_coins

    def list_products(self) -> tuple[ProductSlot, ...]:
        with self._lock:
            return self._inventory.products

    def _set_state(self, new_state: VendorMachineState) -> None:
        self._state = new_state

    def insert_money(self, coins: dict[CoinType, int]) -> int:
        with self._lock:
            return self._state.insert_money(self, coins)

    def select_slot(self, slot_code: str) -> DispenseResult:
        with self._lock:
            return self._state.select_slot(self, slot_code)

    def cancel(self) -> dict[CoinType, int]:
        with self._lock:
            return self._state.cancel(self)

    # --- Operator Operations ---
    def enter_maintenance(self) -> None:
        with self._lock:
            self._state.enter_maintenance(self)

    def exit_maintenance(self) -> None:
        with self._lock:
            self._state.exit_maintenance(self)

    def restock(self, products: list[ProductSlot]) -> tuple[ProductSlot, ...]:
        with self._lock:
            return self._state.restock(self, products)

    def load_cash(self, coins: dict[CoinType, int]) -> dict[CoinType, int]:
        with self._lock:
            return self._state.load_cash(self, coins)

    def collect_cash(self) -> dict[CoinType, int]:
        with self._lock:
            return self._state.collect_cash(self)
