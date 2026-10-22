"""Activation intent supplied by a trusted caller, never by policy values.

Explicit intent replaces automatic GPO enablement only. It does not grant OS
privileges, validate settings, suppress errors, or make a component supported.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ExecutionContext:
    activation: str = 'policy'

    def __post_init__(self):
        if not isinstance(self.activation, str) or self.activation not in ('policy', 'explicit'):
            raise ValueError('activation must be policy or explicit')

    @property
    def is_explicit(self):
        return self.activation == 'explicit'


def policy_context(context=None):
    if context is None:
        return ExecutionContext()
    if not isinstance(context, ExecutionContext):
        raise TypeError('Expected ExecutionContext, not policy data')
    return context
