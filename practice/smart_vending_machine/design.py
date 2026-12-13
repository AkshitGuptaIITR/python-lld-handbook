from __future__ import annotations
from dataclasses import dataclass, field
from uuid import uuid4
from enum import StrEnum, auto
from abc import ABC, abstractmethod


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
        self.product_name = self.product_name.strip()

        if not self.product_name:
            raise ValueError("Product name cannot be empty.")

        if self.unit_price_paise <= 0:
            raise ValueError("Unit price must be positive.")

        if self.stock < 0:
            raise ValueError("Stock cannot be negative")

        self.slot_code = self.slot_code.strip()
        if not self.slot_code:
            raise ValueError("Slot code cannot be empty.")


class Inventory:
    def __init__(self, products: list[ProductSlot]):
        self._product_slot_mapping: dict[str, ProductSlot] = dict()

        for product in products:
            if product.slot_code in self._product_slot_mapping:
                raise ValueError(
                    f"There already exists a slot code: {product.slot_code}"
                )

            self._product_slot_mapping[product.slot_code] = product

        self._products = products

    @property
    def products(self) -> tuple[ProductSlot, ...]:
        return tuple(self._products)

    @property
    def product_slot_mapping(self) -> dict[str, ProductSlot]:
        return dict(self._product_slot_mapping)

    def update_stock(self, products: list[ProductSlot]) -> tuple[ProductSlot, ...]:
        for product in products:
            self._product_slot_mapping[product.slot_code] = product
        self._products = list(self._product_slot_mapping.values())
        return tuple(self._products)

    def select_slot(self, slot_code: str) -> ProductSlot:
        if slot_code not in self._product_slot_mapping:
            raise ValueError(f"There is not slot with code: f{slot_code}")

        if self._product_slot_mapping[slot_code].stock <= 0:
            raise ValueError(
                "The current product does not have any stock available for purchase."
            )

        return self._product_slot_mapping[slot_code]

    def decrement_stock(self, slot_code: str) -> None:
        slot = self.select_slot(slot_code)
        slot.stock -= 1

    def has_any_stock(self) -> bool:
        return any(slot.stock > 0 for slot in self._product_slot_mapping.values())


class MoneyChangeAccounting:
    def __init__(self, coins: dict[CoinType, int]):
        self._reserve: dict[CoinType, int] = dict()
        self._session_coins: dict[CoinType, int] = dict()
        if coins:
            self._validate_and_add(target=self._reserve, coins=coins, allow_zero=True)

    @staticmethod
    def _validate_and_add(
        target: dict[CoinType, int],
        coins: dict[CoinType, int],
        *,
        allow_zero: bool = False,
    ):
        if not coins and not allow_zero:
            raise ValueError("Must provide at least one coin.")

        for coin_type, count in coins.items():
            if coin_type not in COIN_MAPPING:
                raise UnsupportedDenominationError(f"Unsupported coin: {coin_type}")
            if count < 0 or (count == 0 and not allow_zero):
                raise ValueError(f"Invalid coin count {count} for {coin_type}.")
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

    def settle_purchase(self, price_paise: int) -> dict[CoinType, int]:
        change_needed = self.session_balance - price_paise
        if change_needed < 0:
            raise ValueError("Session balance is less than item price.")
        combined: dict[CoinType, int] = dict(self._reserve)
        for coin_type, count in self._session_coins.items():
            combined[coin_type] = combined.get(coin_type, 0) + count

        change_to_return: dict[CoinType, int] = {}
        remaining = change_needed
        for coin_type, coin_value in DENOMINATIONS_DESC:
            if remaining == 0:
                break
            available = combined.get(coin_type, 0)
            if available > 0 and coin_value <= remaining:
                take = min(available, remaining // coin_value)
                change_to_return[coin_type] = take
                combined[coin_type] -= take
                remaining -= take * coin_value

        if remaining > 0:
            raise InsufficientChangeError(
                f"Cannot return exact change of {change_needed} paise."
            )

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
    @property
    @abstractmethod
    def name(self) -> str: ...

    def insert_money(
        self, machine: SmartVendorMachine, coins: dict[CoinType, int]
    ) -> None:
        raise InvalidOperationError(f"Cannot insert money while in {self.name} phase.")

    def select_slot(self, machine: SmartVendorMachine, slot_code: str) -> ProductSlot:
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

    def restock(self, machine: SmartVendorMachine, products: list[ProductSlot]) -> None:
        raise InvalidOperationError(f"Cannot restock while in {self.name} phase.")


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
    def name(self):
        return "HAS_MONEY"

    def cancel(self, machine: SmartVendorMachine) -> None:
        refunded = machine._money_change_accounting.refunded_session()
        machine._set_state(IdleState())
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
        machine._inventory.decrement_stock(slot_code)

        if machine._inventory.has_any_stock():
            machine._set_state(IdleState())
        else:
            machine._set_state(SoldOutState())

        return DispenseResult(product=slot, change=change)

    def insert_money(
        self, machine: SmartVendorMachine, coins: dict[CoinType, int]
    ) -> int:
        return machine._money_change_accounting.insert_session_coins(coins=coins)


class SoldOutState(VendorMachineState):
    @property
    def name(self):
        return "SOLD_OUT"

    def enter_maintenance(self, machine: SmartVendorMachine) -> None:
        machine._set_state(MaintenanceState())


class MaintenanceState(VendorMachineState):
    @property
    def name(self):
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

    def exit_maintenance(self, machine: SmartVendorMachine):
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
        self._inventory: Inventory = inventory
        self._money_change_accounting: MoneyChangeAccounting = money_change_accounting
        if state is not None:
            self._state: VendorMachineState = state
        elif inventory.has_any_stock():
            self._state = IdleState()
        else:
            self._state = SoldOutState()

    @property
    def state_name(self) -> str:
        return self._state.name

    @property
    def session_balance(self) -> int:
        return self._money_change_accounting.session_balance

    @property
    def reserve_coins(self) -> dict[CoinType, int]:
        return self._money_change_accounting.reserve_coins

    def list_products(self) -> tuple[ProductSlot, ...]:
        return self._inventory.products

    def _set_state(self, new_state: VendorMachineState) -> None:
        self._state = new_state

    def insert_money(self, coins: dict[CoinType, int]) -> int:
        return self._state.insert_money(self, coins)

    def select_slot(self, slot_code: str) -> DispenseResult:
        return self._state.select_slot(self, slot_code)

    def cancel(self) -> dict[CoinType, int]:
        return self._state.cancel(self)

    # --- Operator Operations ---
    def enter_maintenance(self) -> None:
        self._state.enter_maintenance(self)

    def exit_maintenance(self) -> None:
        self._state.exit_maintenance(self)

    def restock(self, products: list[ProductSlot]) -> tuple[ProductSlot, ...]:
        return self._state.restock(self, products)

    def load_cash(self, coins: dict[CoinType, int]) -> dict[CoinType, int]:
        return self._state.load_cash(self, coins)

    def collect_cash(self) -> dict[CoinType, int]:
        return self._state.collect_cash(self)
