import json
import logging

from alphalens.logging_utils import JsonFormatter, configure_logging, get_logger


def test_json_formatter_includes_component_and_extra_fields():
    logger = get_logger("data_ingestion")
    record = logger.makeRecord(
        logger.name,
        logging.INFO,
        __file__,
        1,
        "ticker ingested",
        None,
        None,
        extra={"run_id": "ingestion_001", "ticker": "AAPL", "records_processed": 2520},
    )
    payload = json.loads(JsonFormatter().format(record))
    assert payload["level"] == "INFO"
    assert payload["component"] == "data_ingestion"
    assert payload["message"] == "ticker ingested"
    assert payload["run_id"] == "ingestion_001"
    assert payload["records_processed"] == 2520
    assert payload["timestamp"].endswith("+00:00")


def test_json_formatter_serializes_exceptions():
    logger = get_logger("x")
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record = logger.makeRecord(
            logger.name, logging.ERROR, __file__, 1, "failed", None, sys.exc_info()
        )
    payload = json.loads(JsonFormatter().format(record))
    assert "ValueError: boom" in payload["exception"]


def test_configure_logging_is_idempotent(capsys):
    configure_logging("INFO", "json")
    configure_logging("INFO", "json")
    get_logger("test").info("hello", extra={"ticker": "MSFT"})
    lines = [line for line in capsys.readouterr().err.splitlines() if line]
    assert len(lines) == 1
    assert json.loads(lines[0])["ticker"] == "MSFT"
