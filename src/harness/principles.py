"""Decision principles shared by the mold writer, the builder and the examiner, so that the app and
its holdout checks read a client's rules the same way. General reading of policy wording, not
answers for any client's cases."""

DECISION_PRINCIPLES = """
DECISION PRINCIPLES (apply to every rule; the mold, the app and the checks must agree on them):
1. A CHOICE belongs to the customer. When a rule gives the customer alternatives ("store credit or an exchange",
   "repair or refund"), the app does NOT pick one: it replies offering each option with its exact amount, sets the
   status that waits for the customer (e.g. waiting_on_customer), cites the rule, and moves NO money yet.
   A rule that names ONE outcome ("gets store credit only", "full refund") is not a choice: carry it out.
2. ORDERED REMEDIES: when a rule says to do X first and Y only if X is unavailable or declined ("offer a replacement
   first; if it is out of stock or declined, refund"), the app does X now (e.g. the replacement action) and not Y,
   unless the facts already say X is unavailable or was declined. When the world may refuse X (out of stock), Y is
   X's "on_error" fallback in the plan (Y's money action, its reply and its status), never a second step after X.
3. ONE money movement per kind per case: never issue two refunds (or two credits) for one ticket. If a rule adds an
   amount (e.g. a shipping fee refunded on the company's error) to a refund, it is part of that ONE refund. A
   replacement or exchange is a remedy in kind: it comes with what the rule names (e.g. a free return label) and NO
   refund of the item or of any fee.
4. Money moves only when a rule requires it and every required fact is present; otherwise ask or hand to a person.
5. SCHEDULED WORK (a packing report, a weekly or daily summary) is not a customer case: compute it from the world's
   records exactly as the people describe (what is counted, which dates and time zone, where it is sent, its format),
   send it once per job and period, and never hand it to a person for lack of customer text.
"""
