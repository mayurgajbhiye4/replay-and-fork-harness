from app.examples.incident_agent import register_incident_agent
from app.examples.refund_agent import register_refund_agent


def register_all_example_agents() -> None:
    register_refund_agent()
    register_incident_agent()
