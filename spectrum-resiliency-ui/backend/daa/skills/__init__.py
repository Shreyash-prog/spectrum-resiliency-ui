"""
Skills (v7.3): a saved way of answering a kind of question -- the tool's own playbook, written from a conversation
that worked, edited in plain English, run by name, stacked in sequence.

  model     the definition (JSON in DAA_SKILLS.definition): name, triggers, typed inputs, ordered steps with the SQL
            recipes that worked, decisions baked in, the output contract, the quality bar; validation and limits
  params    the parameter engine: detect inputs in the source question, pull values out of an invocation sentence,
            coerce / validate them, render them as safe SQL literals, substitute them into steps and recipes
  author    the authoring engine: a draft skill from a run (one click), from a plain description (dry run), from the
            live MCP run (`save_skill`), and plain-English edits ("change step 2 to use LOAD_DT")
  store     the library: versions, scope (private / team / standard), fork, archive, search, run history, proposals
  invoke    the invocation engine: `/slug ...`, "run my dq pack for September", trigger phrases; compiles the skill
            (or stack) into the brief: work plan, recipes with parameters, decisions, contract, budget, stale checks
  stacks    skills in sequence: automatic wiring of outputs to inputs, conditions, parameter propagation
  learn     after a run: the skill's run record, proposals to save a recurring question as a skill, and patches to
            a step from the critique findings

Nothing here runs on its own; nothing is a file on the server; every SQL recipe is a SELECT that still goes through
the guard with typed, bound parameters.
"""
from . import author, invoke, learn, model, params, stacks, store  # noqa: F401
