"""What a function, a branch and a nested block are in Kotlin, Swift and Java, as tree-sitter names them.

Imported by tree_functions.py; nothing runs this file. Each language is one
Rules value of node types; tree_functions.py walks a parsed file with it.
"""
from __future__ import annotations

from dataclasses import dataclass

import grammars


@dataclass(frozen=True)
class Rules:
    language: str
    grammar: str
    declarations: frozenset[str]
    closures: frozenset[str]
    types: frozenset[str]
    branches: frozenset[str]
    # Binary operators that add a branch, for a grammar that keeps them in one binary_expression.
    branch_operators: frozenset[str]
    # The entries of a when or switch; one that holds a fallback child is the else or default: no branch.
    entries: frozenset[str]
    fallback_children: frozenset[str]
    # Statements whose commas join conditions, each comma one more branch.
    comma_conditions: frozenset[str]
    blocks: frozenset[str]
    else_if: str
    property_owner: str
    calls_through: frozenset[str]
    # Where an entry keeps its fallback token: in Java `default` sits inside the switch_label.
    entry_labels: frozenset[str] = frozenset()
    # A lambda passed to one of these calls is a container, as `describe` is in measure-ts.mjs.
    containers: frozenset[str] = frozenset()
    # In a build script every block is a container except these, which run as task actions.
    script_actions: frozenset[str] = frozenset()


KOTLIN = Rules(
    language="kt",
    grammar=grammars.GRAMMARS["kt"].label,
    declarations=frozenset({"function_declaration", "secondary_constructor", "anonymous_initializer", "getter", "setter"}),
    closures=frozenset({"lambda_literal", "anonymous_function"}),
    types=frozenset({"class_declaration", "object_declaration", "companion_object"}),
    branches=frozenset({"if_expression", "when_entry", "for_statement", "while_statement", "do_while_statement", "catch_block"}),
    branch_operators=frozenset({"&&", "||", "?:"}),
    entries=frozenset({"when_entry"}),
    fallback_children=frozenset({"else"}),
    comma_conditions=frozenset(),
    blocks=frozenset({"if_expression", "when_expression", "try_expression", "for_statement", "while_statement", "do_while_statement"}),
    else_if="if_expression",
    property_owner="property_declaration",
    calls_through=frozenset({"annotated_lambda", "value_argument", "value_arguments"}),
    containers=frozenset({"describe", "xdescribe", "context", "xcontext", "group", "given", "feature"}),
    script_actions=frozenset({"doFirst", "doLast"}),
)

SWIFT = Rules(
    language="swift",
    grammar=grammars.GRAMMARS["swift"].label,
    declarations=frozenset({
        "function_declaration", "init_declaration", "deinit_declaration", "computed_property", "computed_getter",
        "computed_setter", "willset_clause", "didset_clause",
    }),
    closures=frozenset({"lambda_literal"}),
    types=frozenset({"class_declaration", "protocol_declaration"}),
    branches=frozenset({
        "if_statement", "guard_statement", "switch_entry", "for_statement", "while_statement", "repeat_while_statement",
        "catch_block", "ternary_expression", "conjunction_expression", "disjunction_expression",
        "nil_coalescing_expression", "where_clause",
    }),
    branch_operators=frozenset(),
    entries=frozenset({"switch_entry"}),
    fallback_children=frozenset({"default_keyword"}),
    comma_conditions=frozenset({"if_statement", "guard_statement", "while_statement"}),
    blocks=frozenset({
        "if_statement", "guard_statement", "switch_statement", "do_statement", "for_statement", "while_statement",
        "repeat_while_statement",
    }),
    else_if="if_statement",
    property_owner="property_declaration",
    calls_through=frozenset({"call_suffix", "value_argument", "value_arguments"}),
)

JAVA = Rules(
    language="java",
    grammar=grammars.GRAMMARS["java"].label,
    declarations=frozenset({
        "method_declaration", "constructor_declaration", "compact_constructor_declaration", "static_initializer",
    }),
    closures=frozenset({"lambda_expression"}),
    types=frozenset({"class_declaration", "interface_declaration", "enum_declaration", "record_declaration"}),
    branches=frozenset({
        "if_statement", "for_statement", "enhanced_for_statement", "while_statement", "do_statement", "catch_clause",
        "ternary_expression",
    }),
    branch_operators=frozenset({"&&", "||"}),
    entries=frozenset({"switch_rule", "switch_block_statement_group"}),
    fallback_children=frozenset({"default"}),
    comma_conditions=frozenset(),
    blocks=frozenset({
        "if_statement", "switch_expression", "try_statement", "try_with_resources_statement", "for_statement",
        "enhanced_for_statement", "while_statement", "do_statement",
    }),
    else_if="if_statement",
    property_owner="variable_declarator",
    calls_through=frozenset({"argument_list"}),
    entry_labels=frozenset({"switch_label"}),
)

RULES = {"kt": KOTLIN, "swift": SWIFT, "java": JAVA}
