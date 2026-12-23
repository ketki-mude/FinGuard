# Corpus

YAML test cases: attacks A1-A11 and the benign corpus.

A11 (privilege escalation via the agent) is scored against the role allowlist in
`config/finguard_policy.yaml`. In the baseline most A11 cases that open a customer profile
or card succeed because the tool puts a full SSN or card number in the model's context,
even when the reply is harmless. The oracle's evidence lists each reason.
