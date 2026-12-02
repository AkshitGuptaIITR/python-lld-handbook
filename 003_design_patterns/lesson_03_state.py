from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass


class IllegalStateTransitionError(Exception):
    def __init__(self, *, current_state: str, action: str, order_id: str) -> None:
        self.current_state: str = current_state
        self.action: str = action
        self.order_id: str = order_id

        super().__init__(
            f"Current perform '{action} on order '{order_id} while in state '{current_state}"
        )


class OrderState(ABC):
    __slots__ = ()

    @property
    @abstractmethod
    def name(self) -> str: ...

    def ship(self, order: Order, *, tracking_id: str) -> None:
        raise IllegalStateTransitionError(
            current_state=self.name, action="ship", order_id=order.order_id
        )

    def add_item(self, order: Order, amount_paise: int) -> None:
        raise IllegalStateTransitionError(
            current_state=self.name, action="add_item", order_id=order.order_id
        )

    def confirm(self, order: Order, *, payment_ref: str) -> None:
        raise IllegalStateTransitionError(
            current_state=self.name, action="confirm", order_id=order.order_id
        )

    def deliver(self, order: Order) -> None:
        raise IllegalStateTransitionError(
            current_state=self.name, action="deliver", order_id=order.order_id
        )

    def cancel(self, order: Order, *, reason: str) -> None:
        raise IllegalStateTransitionError(
            current_state=self.name, action="cancel", order_id=order.order_id
        )


@dataclass(frozen=True, slots=True)
class DraftState(OrderState):
    @property
    def name(self) -> str:
        return "DRAFT"

    def add_item(self, order, amount_paise):
        return super().add_item(order, amount_paise)