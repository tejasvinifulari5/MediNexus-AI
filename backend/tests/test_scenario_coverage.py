from sqlalchemy.orm import Session

from app.config import GeneratorConfig
from app.services.scenario_coverage import (
    analyze_scenario_coverage,
    render_scenario_coverage_report,
)
from app.services.synthetic_data_generator import generate_dataset


def test_default_dataset_covers_required_supply_chain_scenarios(engine):
    report = generate_dataset(engine, GeneratorConfig())
    with Session(engine) as session:
        coverage = analyze_scenario_coverage(session, report.dataset_id)
        markdown = render_scenario_coverage_report(coverage)

    assert coverage.zero_stock_pairs > 0
    assert coverage.positive_stock_pairs > 0
    assert coverage.healthy_example.estimated_days_of_stock >= 14
    stockout_date = coverage.upcoming_stockout_example.estimated_stockout_date
    assert stockout_date is not None
    assert coverage.upcoming_stockout_example.usable_stock > 0
    assert coverage.upcoming_stockout_open_orders
    assert all(
        order.expected_on > stockout_date
        for order in coverage.upcoming_stockout_open_orders
    )
    assert coverage.transfer_candidate_count >= 3
    assert len(coverage.transfer_examples) == 3
    assert coverage.zero_forecast_warning_pairs > 0
    assert coverage.near_expiry_batch_count > 0
    assert coverage.expiry_example.estimated_remaining_at_expiry > 0
    assert coverage.expired_batch_count > 0
    assert coverage.expiry_writeoff_quantity > 0
    assert coverage.purchase_order_count > 0
    assert coverage.received_order_count > 0
    assert coverage.open_order_count > 0
    assert coverage.delayed_order_count > 0
    assert coverage.short_delivered_order_count > 0
    assert coverage.procurement_gap_medicine_count > 0

    for candidate in coverage.transfer_examples:
        assert candidate.quantity > 0
        assert candidate.quantity <= candidate.donor_usable_stock - candidate.donor_safety_stock
        assert candidate.quantity <= candidate.receiver_shortage
        assert candidate.quantity <= candidate.route_capacity

    assert "Upcoming stockout" in markdown
    assert "Healthy inventory" in markdown
    assert "Approaching-expiry batch" in markdown
    assert "Network procurement gap" in markdown
    assert coverage.dataset_id in markdown
