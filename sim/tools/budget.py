def get_budget(w):
    lim = w.budget_limit
    return {"limit": lim, "spent": w.spent, "remaining": None if lim is None else lim - w.spent}


TOOLS = [(get_budget, False, "Show the team budget limit, amount spent and remaining.", {}, [])]
