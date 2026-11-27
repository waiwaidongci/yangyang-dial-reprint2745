from src.services import quotas


def review_info(review, quota=None):
    info = {"run_id": review.run_id, "decision": review.decision, "note": review.note,
            "created_at": review.created_at}
    if quota is not None:
        info["quota"] = quota
    return info


def submit(session, run_id, payload, actor):
    review, quota = quotas.apply_decision(session, run_id, payload, actor)
    return review_info(review, quota)
