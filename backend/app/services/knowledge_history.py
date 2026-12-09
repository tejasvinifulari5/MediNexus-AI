from __future__ import annotations

from datetime import date, datetime, time, timezone
import hashlib
import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DatasetKnowledgeEvent, PurchaseOrder


class KnowledgeHistoryError(ValueError):
    pass


def end_of_day(value: date) -> datetime:
    return datetime.combine(value, time.max, tzinfo=timezone.utc)


def parse_utc_timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise KnowledgeHistoryError("Knowledge event timestamp is invalid") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise KnowledgeHistoryError("Knowledge event timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def timestamp_text(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise KnowledgeHistoryError("Knowledge event timestamp must include a timezone")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


_ENTITY_FIELDS: dict[str, tuple[str, ...]] = {
    "facility": ("id", "dataset_id", "name", "region", "is_active", "is_synthetic"),
    "medicine": (
        "id",
        "dataset_id",
        "name",
        "strength",
        "form",
        "quantity_unit",
        "is_synthetic",
    ),
    "supplier": ("id", "dataset_id", "name", "is_synthetic"),
    "route": (
        "id",
        "dataset_id",
        "origin_facility_id",
        "destination_facility_id",
        "travel_time_hours",
        "capacity_units",
        "capacity_unit",
        "cost_per_unit",
        "is_available",
        "is_synthetic",
    ),
    "batch": (
        "id",
        "dataset_id",
        "facility_id",
        "medicine_id",
        "supplier_id",
        "purchase_order_id",
        "batch_code",
        "received_on",
        "expires_on",
        "quantity_unit",
        "quantity_received",
        "unit_cost",
        "is_synthetic",
    ),
    "movement": (
        "id",
        "dataset_id",
        "batch_id",
        "facility_id",
        "medicine_id",
        "movement_date",
        "movement_type",
        "quantity",
        "quantity_unit",
        "is_synthetic",
    ),
    "demand": (
        "dataset_id",
        "facility_id",
        "medicine_id",
        "consumption_date",
        "quantity_unit",
        "quantity_requested",
        "quantity_fulfilled",
        "is_synthetic",
    ),
    "purchase_order": (
        "id",
        "dataset_id",
        "facility_id",
        "supplier_id",
        "medicine_id",
        "quantity_unit",
        "quantity_ordered",
        "ordered_on",
        "expected_on",
        "received_on",
        "status",
        "is_synthetic",
    ),
}


def entity_payload(entity_type: str, row: object, **overrides: Any) -> dict[str, Any]:
    fields = _ENTITY_FIELDS.get(entity_type)
    if fields is None:
        raise KnowledgeHistoryError(f"Unsupported knowledge entity: {entity_type}")
    payload = {name: getattr(row, name) for name in fields}
    payload.update(overrides)
    return payload


def entity_id(entity_type: str, payload: dict[str, Any]) -> str:
    if entity_type == "demand":
        return "|".join(
            (
                str(payload["facility_id"]),
                str(payload["medicine_id"]),
                str(payload["consumption_date"]),
            )
        )
    return str(payload["id"])


def _json_value(value: object) -> object:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Unsupported knowledge payload value: {type(value).__name__}")


def serialize_payload(payload: dict[str, Any]) -> str:
    return json.dumps(
        payload,
        default=_json_value,
        sort_keys=True,
        separators=(",", ":"),
    )


def deserialize_payload(payload_json: str) -> dict[str, Any]:
    try:
        payload = json.loads(payload_json)
    except (TypeError, json.JSONDecodeError) as error:
        raise KnowledgeHistoryError("Knowledge event payload is invalid") from error
    if not isinstance(payload, dict):
        raise KnowledgeHistoryError("Knowledge event payload must be an object")
    return payload


def make_knowledge_event(
    *,
    dataset_id: str,
    entity_type: str,
    entity_id_value: str,
    event_type: str,
    effective_at: datetime,
    recorded_at: datetime,
    entity_sequence: int,
    payload: dict[str, Any],
    is_synthetic: bool = True,
) -> DatasetKnowledgeEvent:
    effective_text = timestamp_text(effective_at)
    recorded_text = timestamp_text(recorded_at)
    payload_json = serialize_payload(payload)
    identity = (
        f"{dataset_id}|{entity_type}|{entity_id_value}|{entity_sequence}|"
        f"{event_type}|{effective_text}|{recorded_text}|{payload_json}"
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return DatasetKnowledgeEvent(
        id=f"{dataset_id}-knowledge-{digest[:20]}",
        dataset_id=dataset_id,
        entity_type=entity_type,
        entity_id=entity_id_value,
        event_type=event_type,
        effective_at=effective_text,
        recorded_at=recorded_text,
        entity_sequence=entity_sequence,
        idempotency_key=digest,
        payload_json=payload_json,
        is_synthetic=is_synthetic,
    )


def events_known_at(
    session: Session,
    dataset_id: str,
    entity_type: str,
    cutoff_date: date,
) -> dict[str, DatasetKnowledgeEvent]:
    cutoff = end_of_day(cutoff_date)
    rows = session.scalars(
        select(DatasetKnowledgeEvent)
        .where(
            DatasetKnowledgeEvent.dataset_id == dataset_id,
            DatasetKnowledgeEvent.entity_type == entity_type,
        )
        .order_by(
            DatasetKnowledgeEvent.entity_id,
            DatasetKnowledgeEvent.entity_sequence,
        )
    ).all()
    selected: dict[str, tuple[tuple[datetime, int, datetime], DatasetKnowledgeEvent]] = {}
    last_versions: dict[str, tuple[int, datetime, datetime]] = {}
    for event in rows:
        if not event.is_synthetic:
            raise KnowledgeHistoryError("Non-synthetic knowledge event found")
        effective = parse_utc_timestamp(event.effective_at)
        recorded = parse_utc_timestamp(event.recorded_at)
        previous_version = last_versions.get(event.entity_id)
        if previous_version is not None and (
            event.entity_sequence != previous_version[0] + 1
            or effective < previous_version[1]
            or recorded < previous_version[2]
        ):
            raise KnowledgeHistoryError(
                "Knowledge event sequence or temporal order is incomplete"
            )
        if previous_version is None and event.entity_sequence != 1:
            raise KnowledgeHistoryError("Knowledge event sequence does not start at one")
        last_versions[event.entity_id] = (
            event.entity_sequence,
            effective,
            recorded,
        )
        payload = deserialize_payload(event.payload_json)
        if entity_id(entity_type, payload) != event.entity_id:
            raise KnowledgeHistoryError("Knowledge event identity does not match payload")
        if effective <= cutoff and recorded <= cutoff:
            ordering = (effective, event.entity_sequence, recorded)
            previous = selected.get(event.entity_id)
            if previous is None or ordering > previous[0]:
                selected[event.entity_id] = (ordering, event)
    return {key: value[1] for key, value in selected.items()}


def latest_events(
    session: Session,
    dataset_id: str,
    entity_type: str,
) -> dict[str, DatasetKnowledgeEvent]:
    rows = session.scalars(
        select(DatasetKnowledgeEvent)
        .where(
            DatasetKnowledgeEvent.dataset_id == dataset_id,
            DatasetKnowledgeEvent.entity_type == entity_type,
        )
        .order_by(
            DatasetKnowledgeEvent.entity_id,
            DatasetKnowledgeEvent.entity_sequence,
        )
    ).all()
    latest: dict[str, DatasetKnowledgeEvent] = {}
    last_versions: dict[str, tuple[int, datetime, datetime]] = {}
    for event in rows:
        effective = parse_utc_timestamp(event.effective_at)
        recorded = parse_utc_timestamp(event.recorded_at)
        payload = deserialize_payload(event.payload_json)
        if not event.is_synthetic or entity_id(entity_type, payload) != event.entity_id:
            raise KnowledgeHistoryError("Knowledge event provenance or identity is invalid")
        previous_version = last_versions.get(event.entity_id)
        if previous_version is not None and (
            event.entity_sequence != previous_version[0] + 1
            or effective < previous_version[1]
            or recorded < previous_version[2]
        ):
            raise KnowledgeHistoryError(
                "Knowledge event sequence or temporal order is incomplete"
            )
        if previous_version is None and event.entity_sequence != 1:
            raise KnowledgeHistoryError("Knowledge event sequence does not start at one")
        last_versions[event.entity_id] = (
            event.entity_sequence,
            effective,
            recorded,
        )
        latest[event.entity_id] = event
    return latest


def validate_purchase_order_history(
    session: Session,
    dataset_id: str,
) -> None:
    rows = session.scalars(
        select(DatasetKnowledgeEvent)
        .where(
            DatasetKnowledgeEvent.dataset_id == dataset_id,
            DatasetKnowledgeEvent.entity_type == "purchase_order",
        )
        .order_by(
            DatasetKnowledgeEvent.entity_id,
            DatasetKnowledgeEvent.entity_sequence,
        )
    ).all()
    grouped: dict[str, list[DatasetKnowledgeEvent]] = {}
    for event in rows:
        grouped.setdefault(event.entity_id, []).append(event)
    for order_id, events in grouped.items():
        if not events or events[0].event_type != "created":
            raise KnowledgeHistoryError(
                f"Purchase order {order_id} has no creation event"
            )
        previous: dict[str, Any] | None = None
        for expected_sequence, event in enumerate(events, 1):
            if event.entity_sequence != expected_sequence:
                raise KnowledgeHistoryError(
                    f"Purchase-order event sequence is incomplete for {order_id}"
                )
            current = deserialize_payload(event.payload_json)
            effective = parse_utc_timestamp(event.effective_at)
            recorded = parse_utc_timestamp(event.recorded_at)
            if event.entity_id != entity_id("purchase_order", current):
                raise KnowledgeHistoryError(
                    f"Purchase-order event identity is invalid for {order_id}"
                )
            if expected_sequence == 1:
                if (
                    current["status"] != "open"
                    or current["received_on"] is not None
                    or effective.date()
                    != date.fromisoformat(str(current["ordered_on"]))
                ):
                    raise KnowledgeHistoryError(
                        f"Purchase-order creation state is invalid for {order_id}"
                    )
            elif previous is not None:
                prior_event = events[expected_sequence - 2]
                if (
                    effective < parse_utc_timestamp(prior_event.effective_at)
                    or recorded < parse_utc_timestamp(prior_event.recorded_at)
                ):
                    raise KnowledgeHistoryError(
                        f"Purchase-order event time moves backwards for {order_id}"
                    )
                if event.event_type == "schedule_changed":
                    valid = (
                        previous["status"] == "open"
                        and current["status"] == "open"
                        and previous["expected_on"] != current["expected_on"]
                        and all(
                            previous[field] == current[field]
                            for field in current
                            if field != "expected_on"
                        )
                    )
                elif event.event_type == "quantity_changed":
                    valid = (
                        previous["status"] == "open"
                        and current["status"] == "open"
                        and previous["quantity_ordered"] != current["quantity_ordered"]
                        and all(
                            previous[field] == current[field]
                            for field in current
                            if field != "quantity_ordered"
                        )
                    )
                elif event.event_type == "cancelled":
                    valid = (
                        previous["status"] == "open"
                        and current["status"] == "cancelled"
                        and all(
                            previous[field] == current[field]
                            for field in current
                            if field != "status"
                        )
                    )
                elif event.event_type == "received":
                    valid = (
                        previous["status"] == "open"
                        and current["status"] == "received"
                        and current["received_on"] is not None
                        and all(
                            previous[field] == current[field]
                            for field in current
                            if field not in {"status", "received_on"}
                        )
                        and date.fromisoformat(str(current["received_on"]))
                        == parse_utc_timestamp(event.effective_at).date()
                    )
                elif event.event_type == "receipt_corrected":
                    valid = (
                        previous["status"] == "received"
                        and current["status"] == "received"
                        and previous["received_on"] != current["received_on"]
                        and all(
                            previous[field] == current[field]
                            for field in current
                            if field != "received_on"
                        )
                        and date.fromisoformat(str(current["received_on"]))
                        == parse_utc_timestamp(event.effective_at).date()
                    )
                else:
                    valid = False
                if not valid:
                    raise KnowledgeHistoryError(
                        f"Invalid purchase-order transition for {order_id}"
                    )
            previous = current


def append_knowledge_version(
    session: Session,
    entity_type: str,
    row: object,
    *,
    event_type: str,
    effective_at: datetime,
    idempotency_key: str,
    recorded_at: datetime | None = None,
) -> DatasetKnowledgeEvent:
    if entity_type not in _ENTITY_FIELDS or entity_type == "purchase_order":
        raise KnowledgeHistoryError("Unsupported generic knowledge entity")
    if not getattr(row, "is_synthetic", False):
        raise KnowledgeHistoryError("Knowledge versions require synthetic source rows")
    if not idempotency_key.strip() or len(idempotency_key) > 128:
        raise KnowledgeHistoryError("Knowledge event idempotency key is invalid")
    recorded_at = recorded_at or datetime.now(timezone.utc)
    effective_text = timestamp_text(effective_at)
    effective_at = parse_utc_timestamp(effective_text)
    recorded_at = parse_utc_timestamp(timestamp_text(recorded_at))
    payload = entity_payload(entity_type, row)
    payload_json = serialize_payload(payload)
    key = entity_id(entity_type, payload)
    dataset_id = str(payload["dataset_id"])
    existing = session.scalar(
        select(DatasetKnowledgeEvent).where(
            DatasetKnowledgeEvent.dataset_id == dataset_id,
            DatasetKnowledgeEvent.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        if (
            existing.entity_type == entity_type
            and existing.entity_id == key
            and existing.event_type == event_type
            and existing.effective_at == effective_text
            and existing.payload_json == payload_json
        ):
            return existing
        raise KnowledgeHistoryError(
            "Knowledge event idempotency key was already used for a different version"
        )
    prior = session.scalar(
        select(DatasetKnowledgeEvent)
        .where(
            DatasetKnowledgeEvent.dataset_id == dataset_id,
            DatasetKnowledgeEvent.entity_type == entity_type,
            DatasetKnowledgeEvent.entity_id == key,
        )
        .order_by(DatasetKnowledgeEvent.entity_sequence.desc())
    )
    if prior is not None and (
        effective_at < parse_utc_timestamp(prior.effective_at)
        or recorded_at < parse_utc_timestamp(prior.recorded_at)
    ):
        raise KnowledgeHistoryError(
            "Knowledge version effective or recorded time moves backwards"
        )
    sequence = (prior.entity_sequence if prior is not None else 0) + 1
    event = make_knowledge_event(
        dataset_id=dataset_id,
        entity_type=entity_type,
        entity_id_value=key,
        event_type=event_type,
        effective_at=effective_at,
        recorded_at=recorded_at,
        entity_sequence=sequence,
        payload=payload,
    )
    event.idempotency_key = idempotency_key
    session.add(event)
    session.flush()
    return event


def append_purchase_order_event(
    session: Session,
    order: PurchaseOrder,
    *,
    event_type: str,
    effective_at: datetime,
    idempotency_key: str,
    recorded_at: datetime | None = None,
) -> DatasetKnowledgeEvent:
    allowed = {
        "created",
        "schedule_changed",
        "quantity_changed",
        "cancelled",
        "received",
        "receipt_corrected",
    }
    if event_type not in allowed:
        raise KnowledgeHistoryError("Unsupported purchase-order event type")
    if not order.is_synthetic:
        raise KnowledgeHistoryError("Purchase-order history requires synthetic records")
    if not idempotency_key.strip() or len(idempotency_key) > 128:
        raise KnowledgeHistoryError("Purchase-order idempotency key is invalid")
    effective_text = timestamp_text(effective_at)
    effective_at = parse_utc_timestamp(effective_text)
    payload_json = serialize_payload(entity_payload("purchase_order", order))
    payload = deserialize_payload(payload_json)
    existing = session.scalar(
        select(DatasetKnowledgeEvent).where(
            DatasetKnowledgeEvent.dataset_id == order.dataset_id,
            DatasetKnowledgeEvent.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        if (
            existing.entity_type == "purchase_order"
            and existing.entity_id == order.id
            and existing.event_type == event_type
            and existing.effective_at == effective_text
            and existing.payload_json == payload_json
        ):
            return existing
        raise KnowledgeHistoryError(
            "Purchase-order idempotency key was already used for a different event"
        )

    recorded_at = recorded_at or datetime.now(timezone.utc)
    recorded_text = timestamp_text(recorded_at)
    recorded_at = parse_utc_timestamp(recorded_text)
    prior = session.scalar(
        select(DatasetKnowledgeEvent)
        .where(
            DatasetKnowledgeEvent.dataset_id == order.dataset_id,
            DatasetKnowledgeEvent.entity_type == "purchase_order",
            DatasetKnowledgeEvent.entity_id == order.id,
        )
        .order_by(DatasetKnowledgeEvent.entity_sequence.desc())
    )
    previous_payload = (
        deserialize_payload(prior.payload_json) if prior is not None else None
    )
    if prior is not None and (
        effective_at < parse_utc_timestamp(prior.effective_at)
        or recorded_at < parse_utc_timestamp(prior.recorded_at)
    ):
        raise KnowledgeHistoryError(
            "Purchase-order event effective or recorded time moves backwards"
        )
    if event_type == "created":
        if (
            prior is not None
            or payload["status"] != "open"
            or payload["received_on"] is not None
            or effective_at.date()
            != date.fromisoformat(str(payload["ordered_on"]))
        ):
            raise KnowledgeHistoryError("Invalid purchase-order creation state")
    elif previous_payload is None:
        raise KnowledgeHistoryError("Purchase-order creation history is missing")
    elif event_type == "schedule_changed":
        if (
            previous_payload["status"] != "open"
            or payload["status"] != "open"
            or previous_payload["expected_on"] == payload["expected_on"]
            or any(
                previous_payload[field] != payload[field]
                for field in payload
                if field != "expected_on"
            )
        ):
            raise KnowledgeHistoryError("Invalid purchase-order schedule transition")
    elif event_type == "quantity_changed":
        if (
            previous_payload["status"] != "open"
            or payload["status"] != "open"
            or previous_payload["quantity_ordered"] == payload["quantity_ordered"]
            or any(
                previous_payload[field] != payload[field]
                for field in payload
                if field != "quantity_ordered"
            )
        ):
            raise KnowledgeHistoryError("Invalid purchase-order quantity transition")
    elif event_type == "cancelled" and (
        previous_payload["status"] != "open"
        or payload["status"] != "cancelled"
        or any(
            previous_payload[field] != payload[field]
            for field in payload
            if field != "status"
        )
    ):
        raise KnowledgeHistoryError("Invalid purchase-order cancellation transition")
    elif event_type == "received" and (
        previous_payload["status"] != "open"
        or payload["status"] != "received"
        or payload["received_on"] is None
        or any(
            previous_payload[field] != payload[field]
            for field in payload
            if field not in {"status", "received_on"}
        )
        or date.fromisoformat(str(payload["received_on"])) != effective_at.date()
    ):
        raise KnowledgeHistoryError("Invalid purchase-order receipt transition")
    elif event_type == "receipt_corrected" and (
        previous_payload["status"] != "received"
        or payload["status"] != "received"
        or previous_payload["received_on"] == payload["received_on"]
        or any(
            previous_payload[field] != payload[field]
            for field in payload
            if field != "received_on"
        )
        or date.fromisoformat(str(payload["received_on"])) != effective_at.date()
    ):
        raise KnowledgeHistoryError("Invalid purchase-order receipt correction")

    sequence = (
        session.scalar(
            select(func.max(DatasetKnowledgeEvent.entity_sequence)).where(
                DatasetKnowledgeEvent.dataset_id == order.dataset_id,
                DatasetKnowledgeEvent.entity_type == "purchase_order",
                DatasetKnowledgeEvent.entity_id == order.id,
            )
        )
        or 0
    ) + 1
    event = make_knowledge_event(
        dataset_id=order.dataset_id,
        entity_type="purchase_order",
        entity_id_value=order.id,
        event_type=event_type,
        effective_at=effective_at,
        recorded_at=recorded_at,
        entity_sequence=sequence,
        payload=payload,
    )
    event.idempotency_key = idempotency_key
    session.add(event)
    session.flush()
    return event
