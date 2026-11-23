"""Metabase provisioning: card SQL + filter wiring (no Metabase needed)."""

from commercelake.bi.metabase import DASHBOARDS, PARAMETERS, template_tags


def test_every_card_filters_only_through_known_variables():
    known = {p["slug"] for p in PARAMETERS}
    for _, (_, cards) in DASHBOARDS.items():
        for card in cards:
            tags = template_tags(card.sql)
            assert set(tags) <= known, card.name
            assert "segment" in tags, f"{card.name} ignores the segment filter"


def test_cards_read_only_warehouse_models():
    for _, (_, cards) in DASHBOARDS.items():
        for card in cards:
            sql = card.sql.lower()
            assert "raw." not in sql and "meta." not in sql and "quarantine" not in sql
            assert sql.lstrip().startswith("select")


def test_layout_fits_the_24_column_grid():
    for _, (_, cards) in DASHBOARDS.items():
        for card in cards:
            col, _, width, _ = card.size
            assert col + width <= 24, card.name
