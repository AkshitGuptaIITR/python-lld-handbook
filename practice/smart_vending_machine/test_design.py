from concurrent.futures import ThreadPoolExecutor
import pytest

from practice.smart_vending_machine.design import (
    CoinType,
    HasMoneyState,
    IdleState,
    InsufficientChangeError,
    InsufficientFundsError,
    InvalidOperationError,
    Inventory,
    MaintenanceState,
    MoneyChangeAccounting,
    ProductSlot,
    SlotUnavailableError,
    SmartVendorMachine,
    SoldOutState,
    UnsupportedDenominationError,
)


def _make_machine(
    products: list[ProductSlot] | None = None,
    reserve: dict[CoinType, int] | None = None,
) -> SmartVendorMachine:
    if products is None:
        products = [
            ProductSlot(product_name="Water", unit_price_paise=1_000, stock=2, slot_code="A1"),
            ProductSlot(product_name="Chips", unit_price_paise=1_400, stock=1, slot_code="B1"),
        ]
    inventory = Inventory(products)
    accounting = MoneyChangeAccounting(reserve or {})
    return SmartVendorMachine(inventory=inventory, money_change_accounting=accounting)


def test_load_and_collect_cash_outside_maintenance_raise_invalid_operation() -> None:
    machine = _make_machine()

    with pytest.raises(InvalidOperationError):
        machine.load_cash({CoinType.RUPEE_1: 1})

    with pytest.raises(InvalidOperationError):
        machine.collect_cash()

    machine.insert_money({CoinType.RUPEE_10: 1})
    with pytest.raises(InvalidOperationError):
        machine.load_cash({CoinType.RUPEE_1: 1})
    with pytest.raises(InvalidOperationError):
        machine.collect_cash()


def test_sold_out_machine_transitions_and_blocks_cash_ops() -> None:
    machine = _make_machine(products=[])
    assert machine.state_name == "SOLD_OUT"

    with pytest.raises(InvalidOperationError):
        machine.insert_money({CoinType.RUPEE_5: 1})
    with pytest.raises(InvalidOperationError):
        machine.load_cash({CoinType.RUPEE_5: 1})
    with pytest.raises(InvalidOperationError):
        machine.collect_cash()

    machine.enter_maintenance()
    assert machine.state_name == "MAINTENANCE"
    machine.restock([ProductSlot(product_name="Soda", unit_price_paise=1_500, stock=1, slot_code="c1")])
    machine.exit_maintenance()
    assert machine.state_name == "IDLE"


def test_slot_code_normalization_and_slot_unavailable_error() -> None:
    machine = _make_machine(
        products=[
            ProductSlot(product_name="Juice", unit_price_paise=1_000, stock=1, slot_code=" a1 "),
            ProductSlot(product_name="Empty", unit_price_paise=1_000, stock=0, slot_code="a2"),
        ]
    )

    machine.insert_money({CoinType.RUPEE_10: 1})

    with pytest.raises(SlotUnavailableError):
        machine.select_slot("Z9")

    with pytest.raises(SlotUnavailableError):
        machine.select_slot("   ")

    with pytest.raises(SlotUnavailableError):
        machine.select_slot("A2")

    # Normalized lookup succeeds and decrements stock to 0
    result = machine.select_slot("  a1 ")
    assert result.product.slot_code == "A1"
    assert result.product.stock == 0
    assert result.change == {}
    assert machine.state_name == "SOLD_OUT"


def test_non_greedy_exact_change_succeeds() -> None:
    # Price = 14 Rs (1400p), inserted = 20 Rs (2000p) -> change = 6 Rs (600p).
    # Reserve has 1x 5Rs + 3x 2Rs + 0x 1Rs. Greedy takes 5Rs and fails on 1Rs;
    # exact solver must select 3x 2Rs = 6Rs.
    machine = _make_machine(
        products=[ProductSlot(product_name="Chips", unit_price_paise=1_400, stock=1, slot_code="B1")],
        reserve={CoinType.RUPEE_5: 1, CoinType.RUPEE_2: 3},
    )

    machine.insert_money({CoinType.RUPEE_20: 1})
    result = machine.select_slot("B1")

    assert result.change == {CoinType.RUPEE_2: 3}
    assert machine.reserve_coins == {CoinType.RUPEE_20: 1, CoinType.RUPEE_5: 1}
    assert machine.session_balance == 0
    assert machine.state_name == "SOLD_OUT"


def test_insufficient_change_preserves_session_and_stock() -> None:
    machine = _make_machine(
        products=[ProductSlot(product_name="Snack", unit_price_paise=1_300, stock=1, slot_code="A1")],
        reserve={CoinType.RUPEE_5: 1},
    )

    machine.insert_money({CoinType.RUPEE_20: 1})
    with pytest.raises(InsufficientChangeError):
        machine.select_slot("A1")

    assert machine.state_name == "HAS_MONEY"
    assert machine.session_balance == 2_000
    assert machine.list_products()[0].stock == 1
    assert machine.cancel() == {CoinType.RUPEE_20: 1}
    assert machine.state_name == "IDLE"


def test_insufficient_funds_preserves_session_and_accounting_raises_domain_error() -> None:
    machine = _make_machine()
    machine.insert_money({CoinType.RUPEE_5: 1})

    with pytest.raises(InsufficientFundsError):
        machine.select_slot("A1")

    assert machine.state_name == "HAS_MONEY"
    assert machine.session_balance == 500

    accounting = MoneyChangeAccounting()
    accounting.insert_session_coins({CoinType.RUPEE_5: 1})
    with pytest.raises(InsufficientFundsError):
        accounting.settle_purchase(1_000)


def test_coin_and_product_validation_rejects_raw_strings_and_booleans() -> None:
    machine = _make_machine()

    with pytest.raises(UnsupportedDenominationError):
        machine.insert_money({"rupee_1": 1})  # type: ignore[dict-item]

    with pytest.raises(ValueError):
        machine.insert_money({CoinType.RUPEE_1: True})  # type: ignore[dict-item]

    with pytest.raises(ValueError):
        ProductSlot(product_name="Gum", unit_price_paise=True, stock=1, slot_code="A1")  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        ProductSlot(product_name="Gum", unit_price_paise=100, stock=False, slot_code="A1")  # type: ignore[arg-type]


def test_inventory_encapsulation_and_atomic_restock_validation() -> None:
    slot = ProductSlot(product_name="Cola", unit_price_paise=2_000, stock=1, slot_code="A1")
    inv = Inventory([slot])
    slot.stock = 999  # Mutating caller's instance must not affect inventory
    assert inv.products[0].stock == 1

    machine = SmartVendorMachine(inv, MoneyChangeAccounting())
    machine.list_products()[0].stock = 500  # Mutating listed snapshot must not affect inventory
    assert machine.list_products()[0].stock == 1

    machine.enter_maintenance()
    with pytest.raises(ValueError):
        machine.restock([])

    with pytest.raises(ValueError):
        machine.restock(
            [
                ProductSlot(product_name="Tea", unit_price_paise=1_000, stock=2, slot_code="B1"),
                ProductSlot(product_name="Coffee", unit_price_paise=1_500, stock=2, slot_code="b1"),
            ]
        )
    # Failed restock leaves inventory untouched
    assert [p.slot_code for p in machine.list_products()] == ["A1"]


def test_initial_state_invariants_validated() -> None:
    empty_inv = Inventory([])
    populated_inv = Inventory([ProductSlot(product_name="Water", unit_price_paise=500, stock=1, slot_code="A1")])

    with pytest.raises(InvalidOperationError):
        SmartVendorMachine(empty_inv, MoneyChangeAccounting(), state=IdleState())

    with pytest.raises(InvalidOperationError):
        SmartVendorMachine(populated_inv, MoneyChangeAccounting(), state=SoldOutState())

    with pytest.raises(InvalidOperationError):
        SmartVendorMachine(populated_inv, MoneyChangeAccounting(), state=HasMoneyState())

    acc = MoneyChangeAccounting()
    acc.insert_session_coins({CoinType.RUPEE_5: 1})
    with pytest.raises(InvalidOperationError):
        SmartVendorMachine(populated_inv, acc)

    # Valid explicit maintenance startup works
    m = SmartVendorMachine(empty_inv, MoneyChangeAccounting(), state=MaintenanceState())
    assert m.state_name == "MAINTENANCE"


def test_concurrent_purchases_do_not_oversell_last_item() -> None:
    machine = _make_machine(
        products=[ProductSlot(product_name="Rare", unit_price_paise=1_000, stock=1, slot_code="A1")],
        reserve={CoinType.RUPEE_10: 5},
    )

    def attempt_buy() -> str:
        try:
            machine.insert_money({CoinType.RUPEE_10: 1})
            machine.select_slot("A1")
            return "bought"
        except (InvalidOperationError, SlotUnavailableError):
            return "rejected"

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(lambda _: attempt_buy(), range(4)))

    assert outcomes.count("bought") == 1
    assert machine.list_products()[0].stock == 0
    assert machine.state_name == "SOLD_OUT"
