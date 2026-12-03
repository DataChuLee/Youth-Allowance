"""판정 핸들러 레지스트리. 키는 schema.yaml 액션의 handler_key다."""

from app.ontology.handlers.bonus import calc_employment_bonus
from app.ontology.handlers.eligibility import check_eligibility
from app.ontology.handlers.exceptions import explain_exceptions
from app.ontology.handlers.lookup import lookup_objects
from app.ontology.handlers.loss import check_loss
from app.ontology.handlers.rounds import find_round
from app.ontology.handlers.spending import evaluate_spending

HANDLERS = {
    "eligibility": check_eligibility,
    "spending": evaluate_spending,
    "loss": check_loss,
    "bonus": calc_employment_bonus,
    "round": find_round,
    "exceptions": explain_exceptions,
    "lookup": lookup_objects,
}
