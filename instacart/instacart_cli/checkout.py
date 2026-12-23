"""Instacart's checkout session for one cart: delivery slots, tip, charges and the order itself."""
import base64
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .order_records import cents

CLIENT_INFO = {"applePayEligible": False, "googlePayEligible": False, "venmoAddable": True}
SLOTS = "pricedServiceOptionsResourceRequirementIdentifier"
TIP = "tipsResourceRequirementIdentifier"
PAYMENT = "paymentsResourceRequirementIdentifier"


class Rejected(Exception):
    """The order cannot go ahead. ``reason`` is one of the stop reasons ``orders create`` prints."""

    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason


def refusal(answer: Dict[str, Any]) -> str:
    error = (answer.get("errors") or [answer])[0]
    text = (error.get("viewSection") or {}).get("headerString") or error.get("errorCode")
    return error["__typename"] + (f": {text}" if text else "")


def _text(sections: List[Dict[str, Any]]) -> str:
    return "".join(section.get("text") or section.get("content") or "" for section in sections).strip()


def _amount(text: str) -> Optional[int]:
    return 0 if text.lower() == "free" else cents(text)


def _varint(data: bytes, at: int) -> Tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[at]
        value |= (byte & 0x7F) << shift
        at, shift = at + 1, shift + 7
        if byte < 0x80:
            return value, at


def _fields(data: bytes) -> Dict[int, Any]:
    """Fields of a protocol buffer message that holds only numbers and nested values."""
    fields, at = {}, 0
    while at < len(data):
        tag, at = _varint(data, at)
        value, at = _varint(data, at)
        if tag & 7 == 2:  # length-prefixed
            value, at = data[at : at + value], at + value
        fields[tag >> 3] = value
    return fields


def _slot_id(token: str) -> str:
    return str(_token_fields(token)[1])


def _token_fields(token: str) -> Dict[int, Any]:
    body = token.split(".")[1]
    return _fields(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def _slot_record(option: Dict[str, Any]) -> Dict[str, Any]:
    """A delivery window. The page shows only text such as "Tomorrow, Dec 23"; the exact times are in the token."""
    start, end = (
        datetime.fromtimestamp(_fields(_fields(_token_fields(option["serviceOptionToken"])[16])[side])[1], timezone.utc)
        .astimezone()
        .isoformat()
        for side in (1, 2)
    )
    return {
        "slot_id": option["serviceOptionId"],
        "starts_at": start,
        "ends_at": end,
        "fee_cents": _amount(_text(option["viewSection"]["priceFormattedAttributesString"]["sections"])),
    }


class Checkout:
    """Opens a checkout session. Nothing is ordered until ``place``."""

    def __init__(self, client, store, dry_run: bool):
        self._client = client
        self._dry_run = dry_run
        self._tracking = {"pageViewId": str(uuid.uuid4()), "checkoutTrackingUuid": str(uuid.uuid4())}
        self._resources: Dict[str, Any] = {}
        self._selections: Dict[str, Any] = {}
        session = self._read(
            "InitializeCheckout",
            {
                "cartId": store.cart_id,
                "shopId": store.shop_id,
                "userLocation": {
                    "addressId": store.address_id,
                    "postalCode": store.postal_code,
                    "coordinates": store.coordinates,
                },
                "serviceType": "DELIVERY",
                "clientInfo": CLIENT_INFO,
                "surface": "checkout",
            },
        )
        self._session_id = session["checkoutData"]["checkoutSessionId"]
        if session["viewSection"]["buttons"]["optInTermsAndConditionsVariant"] == "true":
            raise Rejected("checkout_blocked", "Instacart asks for its purchase terms to be accepted at checkout.")

    def _read(self, operation: str, variables: Dict[str, Any]) -> Dict[str, Any]:
        # Safe to repeat: these open a session or set the slot and tip to a given value. Nothing is ordered.
        data = self._client.graphql(operation, {**variables, "checkoutCreationTrackingParams": self._tracking})
        session = next(iter(data.values()))
        if "checkoutResourceCollection" not in session:
            raise Rejected("checkout_blocked", f"Instacart refused to continue checkout: {refusal(session)}")
        for known, answered in (
            (self._resources, session["checkoutResourceCollection"]["resources"]),
            (self._selections, session["checkoutResourceSelections"]["selections"]),
        ):
            known.update({part["resourceRequirementIdentifier"]: part for part in answered})
        self._pending = session["checkoutResourceRequirements"]["pendingRequirements"]
        return session

    def _update(self, change: Dict[str, Any]) -> None:
        """Change the session. UNPROVEN: read from the site's code, never sent to Instacart."""
        self._read(
            "UpdateCheckout",
            {"checkoutSessionId": self._session_id, "checkoutUpdates": {"clientInfo": CLIENT_INFO, **change}},
        )

    # ==================== Delivery slot ====================

    def _slot_options(self) -> Iterator[Dict[str, Any]]:
        offered = self._resources.get(SLOTS, {}).get("pricedServiceOptions") or {}
        for layer in (offered.get("presentableFormat") or {}).get("layeredOptions") or []:
            option = layer["layeredOption"]
            if option.get("serviceOption") and not option["disabled"]:
                yield option["serviceOption"]
            for day in option.get("dateGroups") or []:
                yield from day["serviceOptionLines"]

    def slots(self) -> List[Dict[str, Any]]:
        return sorted(map(_slot_record, self._slot_options()), key=lambda slot: (slot["starts_at"], slot["ends_at"]))

    def _selected_slot(self) -> Optional[str]:
        token = self._selections.get(SLOTS, {}).get("serviceOptionSelectionToken")
        return token and _slot_id(token)

    def choose_slot(self, slot_id: str) -> None:
        if self._selected_slot() == slot_id:
            return
        token = next(o["serviceOptionToken"] for o in self._slot_options() if o["serviceOptionId"] == slot_id)
        self._update({"serviceOptionUpdate": {"serviceOptionToken": token}})
        if self._selected_slot() != slot_id:
            raise Rejected("slot_unavailable", f"Instacart did not accept slot {slot_id}.")

    # ==================== Tip ====================

    def tip_cents(self) -> int:
        """The tip on the order now. Instacart preselects one."""
        selected = self._selections.get(TIP, {})
        tip = selected.get("customTipAmount") or next(
            (
                option["amount"]
                for option in self._resources[TIP]["tipResponse"]["tipOptions"]
                if option["tipInputToken"] == selected.get("tipInputToken")
            ),
            {"amount": 0},
        )
        return round(tip["amount"] * 100)

    def choose_tip(self, tip_cents: int) -> None:
        if self.tip_cents() == tip_cents:
            return
        amount = {"amount": tip_cents / 100, "currencyCode": "USD"}
        self._update({"tipsUpdate": {"tippingFields": {"customTipAmount": amount}}})
        if self.tip_cents() != tip_cents:
            raise Rejected("checkout_blocked", f"Instacart did not accept a tip of {tip_cents} cents.")

    # ==================== Charges ====================

    def charges(self) -> Dict[str, Any]:
        """What the order costs now, as the checkout page shows it.

        The breakdown is None when its lines and the accepted tip do not add up to the total,
        or it shows another tip.
        """
        invoice = self._client.graphql(
            "CheckoutDraftOrderInvoiceV2",
            {"checkoutSessionId": self._session_id, "checkoutCreationTrackingParams": self._tracking},
        )["checkoutDraftOrderInvoiceV2"]
        if "checkoutTotalsPresenter" not in invoice:
            raise Rejected("checkout_blocked", f"Instacart gave no total: {refusal(invoice)}")

        total, subtotal, tax, tip, fees = None, 0, 0, self.tip_cents(), []
        shown_tip = tip  # the page does not always list the tip
        for row in invoice["checkoutTotalsPresenter"]["viewSection"]["checkoutTotalsV2"]["checkoutTotals"]:
            label = _text(row["labelStringFormatted"]["sections"])
            # A reduced amount comes as the old one, struck through, and then the new one.
            sections = row["amountStringFormatted"]["sections"]
            amount = _amount(_text([part for part in sections if part.get("name") != "line_through"]))
            if label == "Total":
                total = amount
            elif label == "Subtotal":
                subtotal = amount
            elif label.lower().endswith(("tax", "taxes")):
                tax += amount or 0
            elif "tip" in label.lower().split():
                shown_tip = amount
            else:
                fees.append({"name": label, "cents": amount})
        if total is None:
            raise Rejected("checkout_blocked", "Instacart's checkout page shows no total.")

        amounts = [subtotal, tax, tip, *(fee["cents"] for fee in fees)]
        if None in amounts or shown_tip != tip or sum(amounts) != total:
            return {"total_cents": total}
        return {
            "subtotal_cents": subtotal,
            "fees": fees,
            "fees_cents": sum(fee["cents"] for fee in fees),
            "tax_cents": tax,
            "tip_cents": tip,
            "total_cents": total,
        }

    # ==================== The order ====================

    def check_ready(self) -> None:
        """Stop when checkout still needs something only a person can give."""
        if self._pending:
            missing = ", ".join(part["__typename"] for part in self._pending)
            raise Rejected("checkout_blocked", f"Checkout is still missing: {missing}")
        payment = self._resources[PAYMENT]["buyFlowInstruments"]
        verify = (payment["ownershipVerificationRequiredInstruments"] or {}).get("instruments") or []
        selected = {
            method["instrumentReference"]
            for row in payment["payWithSectionV2"]["rows"]
            for method in row.get("savedPaymentMethods") or []
            if method["isSelected"]
        }
        if selected & {instrument["instrumentReference"] for instrument in verify}:
            raise Rejected("checkout_blocked", "Instacart asks for the security code of the selected card.")

    def place(self) -> Dict[str, Any]:
        """Place the order. This spends money.

        UNPROVEN: the request and its answers were read from the site's code. It has never
        been sent. The site also sends a reCAPTCHA token, which this tool does not have.
        """
        if self._dry_run:
            raise RuntimeError("A dry run never places an order.")
        forter = next((c["value"] for c in self._client.config.cookies if c["name"] == "forterToken"), None)
        return self._client.graphql(
            "FinalizeCheckout",
            {
                "checkoutSessionId": self._session_id,
                "paymentsClientInfo": CLIENT_INFO,
                "checkoutCreationTrackingParams": self._tracking,
                "riskData": {"recaptchaToken": None, "forterToken": forter},
            },
            retry=False,
        )["finalizeCheckout"]
