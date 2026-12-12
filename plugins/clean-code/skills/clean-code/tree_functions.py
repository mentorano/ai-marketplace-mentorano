"""Function measurement for Kotlin, Swift and Java through tree-sitter.

Imported by measure.py; nothing runs this file. The rules follow
measure-ts.mjs, so a number means the same in every language:

- A function is a declaration with a body: a function (local and extension
  functions too), a constructor or init block, a property accessor, a
  computed property, a subscript, a property observer. A declaration without
  a body (interface, protocol, abstract) is not measured; a Kotlin primary
  constructor is not a function.
- A lambda or closure is measured on its own when it is assigned to a
  property or when no function encloses it; otherwise it belongs to its
  enclosing function, adds its branches to it and adds no depth. A trailing
  lambda in Compose or SwiftUI is therefore part of its function.
- cc counts if, guard, a when or switch entry (not else or default), loops,
  catch, ?:, ?? and the ternary, && and ||, the commas between Swift
  conditions and a for-where. A safe call (?.) is no branch.
- depth counts if, guard, when, switch, try or do, and loops; an else-if
  stays at the depth of its if. Kotlin has no ternary, so an if used as a
  value is an if.
- Java follows the Kotlin rules; tree_rules.py holds the node types of each
  language.
- A container, as `describe` is in measure-ts.mjs, is not measured and
  encloses nothing: a Kotest or Spek block, a lambda passed to a supertype
  constructor, the init of a `...Spec` class, and every block of a Gradle
  script except a task action; a lambda assigned to a property stays a
  function value there too.

The grammars lag the compilers and reject some valid code (Kotlin: `open`
as a name, some calls with a trailing lambda; Swift: regex literals,
`nonisolated(unsafe)`, `()` as a value), so such a file goes on: each region
the grammar cannot read is listed as unparsed, a function that holds one is
not measured, and every other function of the file is.
"""
from __future__ import annotations

from pathlib import Path

import grammars
from languages import FunctionMeasure, _display
from tree_nodes import is_error, node_text, read_bytes, unparsed
from tree_rules import RULES, Rules
from typescript import Parsed

TITLE_LIMIT = 60


_ACCESSORS = frozenset({"computed_getter", "computed_setter"})
_BODIES = frozenset({"function_body", "block", "statements", "computed_property", "constructor_body"})
_ALWAYS_BODIED = frozenset({"secondary_constructor", "anonymous_initializer", "deinit_declaration", "static_initializer"})
_CONSTRUCTORS = frozenset({"secondary_constructor", "constructor_declaration", "compact_constructor_declaration"})
_JAVA_PARAMETERS = frozenset({"formal_parameter", "spread_parameter"})
_ACCESSOR_SUFFIXES = {
    "getter": "get", "setter": "set", "computed_getter": "get", "computed_setter": "set",
    "willset_clause": "willSet", "didset_clause": "didSet",
}
_BRACED = frozenset({"willset_clause", "didset_clause", "computed_getter", "computed_setter"})


def _is_comment(node) -> bool:
    return "comment" in node.type


def _code_children(node) -> list:
    """The named children without comments, which every grammar keeps as named nodes."""
    return [child for child in node.named_children if not _is_comment(child)]


def _kotlin_property_name(prop) -> str | None:
    declared = next((child for child in prop.children if child.type == "variable_declaration"), None)
    return node_text(declared.children[0]) if declared is not None else None


def _java_variable_name(declarator) -> str | None:
    name = declarator.child_by_field_name("name")
    return node_text(name) if name is not None else None


def _binding_pattern(prop, part):
    """The pattern `part` is bound to: in `let a = { }, b = { }` each closure follows its own pattern."""
    before = [child for child in prop.children if child.type == "pattern" and child.end_byte <= part.start_byte]
    return before[-1] if before else prop.child_by_field_name("name")


def _swift_property_name(prop, part) -> str | None:
    pattern = _binding_pattern(prop, part)
    if pattern is None:
        return None
    bound = pattern.child_by_field_name("bound_identifier")
    if bound is None:
        bound = next((child for child in pattern.children if child.type == "simple_identifier"), None)
    return node_text(bound) if bound is not None else None


def _value_arguments(call):
    """The argument list of a call: a child in Kotlin, inside the call suffix in Swift."""
    for node in (call, *call.children):
        found = next((child for child in node.children if child.type == "value_arguments"), None)
        if found is not None:
            return found
    return None


def _first_argument(call):
    arguments = _value_arguments(call)
    first = arguments.named_children[0] if arguments is not None and arguments.named_children else None
    return first.named_children[-1] if first is not None and first.named_children else None


def _title(literal) -> str:
    """A string first argument as the title of a call name: `test("adds")`; nothing for any other argument."""
    if literal is None or "string" not in literal.type:
        return ""
    text = node_text(literal).strip('"')
    return '"' + (text if len(text) <= TITLE_LIMIT else f"{text[:TITLE_LIMIT]}…") + '"'


# --- Which nodes are functions ------------------------------------------------

def _children(node, kind: str) -> list:
    return [child for child in node.children if child.type == kind]


def _supertype_name(specifier) -> str | None:
    """`Spec` for `: a.b.Spec()`; a type argument (`Base<WorkerSpec>`) is not the supertype."""
    holders = [specifier, *specifier.children]
    user_type = next((found for holder in holders for found in _children(holder, "user_type")), None)
    identifiers = _children(user_type, "identifier") if user_type is not None else []
    return node_text(identifiers[-1]) if identifiers else None


def _supertype_names(node) -> list[str]:
    specifiers = [found for holder in _children(node, "delegation_specifiers") for found in _children(holder, "delegation_specifier")]
    return [name for name in map(_supertype_name, specifiers) if name is not None]


def _is_spec_class(node) -> bool:
    """A Kotest or Spek test class: a supertype named `...Spec` or `Spek`."""
    return any(name.endswith("Spec") or name == "Spek" for name in _supertype_names(node))


class _Tree:
    """The measuring rules of one language applied to one parsed file."""

    def __init__(self, rules: Rules, build_script: bool = False):
        self.rules = rules
        self.build_script = build_script
        self._containers: dict[int, bool] = {}

    def has_body(self, node) -> bool:
        if node.type in _ALWAYS_BODIED or node.type == "computed_property":
            return True
        if node.type in _BRACED:
            # A protocol requirement `{ get set }` names the accessors and has no braces of its own.
            return any(child.type == "{" for child in node.children)
        return any(child.type in _BODIES for child in node.children)

    def is_declaration(self, node) -> bool:
        if node.type not in self.rules.declarations or not self.has_body(node):
            return False
        # A computed property with get and set is measured as its two accessors.
        return node.type != "computed_property" or not any(child.type in _ACCESSORS for child in node.children)

    def is_function_like(self, node) -> bool:
        return node.type in self.rules.declarations or node.type in self.rules.closures

    def is_assigned(self, node) -> bool:
        return node.parent is not None and node.parent.type == self.rules.property_owner

    def has_enclosing_function(self, node) -> bool:
        """A container encloses nothing: the lambdas inside it are measured as if it were not there."""
        parent = node.parent
        while parent is not None:
            if self.is_function_like(parent) and not self.is_container(parent):
                return True
            parent = parent.parent
        return False

    def passed_to(self, closure):
        """The call or constructor a closure is an argument of, or None."""
        call = closure.parent
        while call is not None and call.type in self.rules.calls_through:
            call = call.parent
        return call

    def callee(self, call):
        """The called expression; `describe("a") { }` wraps the call `describe("a")`."""
        if call is None or call.type != "call_expression":
            return None
        target = call.children[0]
        return target.children[0] if target.type == "call_expression" else target

    def callee_name(self, call) -> str | None:
        target = self.callee(call)
        if target is None:
            return None
        named = target.named_children
        return node_text(named[-1]) if target.type == "navigation_expression" and named else node_text(target)

    def is_container(self, node) -> bool:
        if node.id not in self._containers:
            self._containers[node.id] = self._container(node)
        return self._containers[node.id]

    def _container(self, node) -> bool:
        if node.type == "anonymous_initializer":
            owner = node.parent.parent if node.parent is not None else None
            return owner is not None and _is_spec_class(owner)
        return node.type in self.rules.closures and not self.is_assigned(node) and self._container_closure(node)

    def _container_closure(self, node) -> bool:
        call = self.passed_to(node)
        if call is not None and call.type == "constructor_invocation":
            return True
        name = self.callee_name(call)
        if name in self.rules.containers:
            return True
        return self.build_script and name not in self.rules.script_actions and not self.has_enclosing_function(node)

    def is_measured(self, node) -> bool:
        if self.is_container(node):
            return False
        if node.type in self.rules.closures:
            return self.is_assigned(node) or not self.has_enclosing_function(node)
        return self.is_declaration(node)

    # --- Names ----------------------------------------------------------------

    def property_name(self, node) -> str | None:
        """The name of the property or subscript an accessor, observer or closure belongs to."""
        part, parent = node, node.parent
        while parent is not None:
            if parent.type == "subscript_declaration":
                return "subscript"
            if parent.type == self.rules.property_owner:
                return self.declared_name(parent, part)
            if self.is_function_like(parent) and self.is_measured(parent):
                return None
            part, parent = parent, parent.parent
        return None

    def declared_name(self, prop, part) -> str | None:
        if self.rules.language == "swift":
            return _swift_property_name(prop, part)
        return _kotlin_property_name(prop) if self.rules.language == "kt" else _java_variable_name(prop)

    def type_name(self, node) -> str:
        name = node.child_by_field_name("name")
        if name is not None:
            return node_text(name)
        identifiers = [child for child in node.children if child.type in ("identifier", "type_identifier")]
        return node_text(identifiers[0]) if identifiers else "Companion"

    def function_name(self, node) -> str:
        name = node.child_by_field_name("name")
        if name is None:
            return "anonymous"
        receiver = [
            child for child in node.children
            if child.is_named and child.end_byte <= name.start_byte and child.type not in ("modifiers", "type_parameters")
            and not _is_comment(child)
        ]
        return f"{node_text(receiver[0])}.{node_text(name)}" if receiver and self.rules.language == "kt" else node_text(name)

    def accessor_name(self, node) -> str:
        suffix = _ACCESSOR_SUFFIXES.get(node.type)
        owner = self.property_name(node) or "anonymous"
        return f"{owner}.{suffix}" if suffix else owner

    def call_name(self, node) -> str | None:
        """A closure nothing names is named after the call it is passed to: `lazy()`, `test("adds")`."""
        call = self.passed_to(node)
        target = self.callee(call)
        return None if target is None else f"{node_text(target)}({_title(_first_argument(call))})"

    def short_name(self, node) -> str:
        kind = node.type
        if kind in self.rules.closures:
            # `val x = { }` and `val x by lazy { }`: the property names a closure no function stands between.
            return self.property_name(node) or self.call_name(node) or "anonymous"
        if kind in _CONSTRUCTORS:
            return "constructor"
        if kind == "static_initializer":
            return "static"
        if kind in ("anonymous_initializer", "init_declaration"):
            return "init"
        if kind == "deinit_declaration":
            return "deinit"
        if kind in ("function_declaration", "method_declaration"):
            return self.function_name(node)
        return self.accessor_name(node)

    def qualified_name(self, node) -> str:
        parts = [self.short_name(node)]
        parent = node.parent
        while parent is not None:
            if parent.type in self.rules.types:
                parts.append(self.type_name(parent))
            elif self.is_function_like(parent) and self.is_measured(parent):
                parts.append(self.short_name(parent))
            parent = parent.parent
        return ".".join(reversed(parts))

    # --- Measures -------------------------------------------------------------

    def own_nodes(self, fn):
        """Every node inside fn without entering another measured function."""
        stack = list(fn.children)
        while stack:
            node = stack.pop()
            if self.is_function_like(node) and self.is_measured(node):
                continue
            yield node
            stack.extend(node.children)

    def is_branch(self, node) -> int:
        rules = self.rules
        if node.type in rules.entries:
            labels = [child for child in node.children if child.type in rules.entry_labels]
            tokens = [*node.children, *(token for label in labels for token in label.children)]
            return int(not any(token.type in rules.fallback_children for token in tokens))
        if node.type in rules.branches:
            return 1
        if node.type == "binary_expression":
            operator = node.child_by_field_name("operator")
            return int(operator is not None and operator.type in rules.branch_operators)
        return 0

    def complexity(self, fn) -> int:
        cc = 1
        for node in self.own_nodes(fn):
            cc += self.is_branch(node)
            if node.type in self.rules.comma_conditions:
                cc += sum(child.type == "," for child in node.children)
        return cc

    def is_else_if(self, parent, child) -> bool:
        if parent.type != self.rules.else_if or child.type != self.rules.else_if:
            return False
        previous = child.prev_sibling
        while previous is not None and _is_comment(previous):
            previous = previous.prev_sibling
        return previous is not None and previous.type == "else"

    def nested(self, node, current: int):
        """Each child of node with its depth; a child that is a measured function is its own row."""
        for child in node.children:
            if self.is_function_like(child) and self.is_measured(child):
                continue
            step = 1 if child.type in self.rules.blocks and not self.is_else_if(node, child) else 0
            yield child, current + step

    def depth(self, fn) -> int:
        best = 0
        stack = [(fn, 0)]
        while stack:
            node, current = stack.pop()
            best = max(best, current)
            stack.extend(self.nested(node, current))
        return best

    def owner_params(self, node) -> int:
        parent = node.parent
        while parent is not None and parent.type not in ("subscript_declaration", self.rules.property_owner):
            parent = parent.parent
        if parent is None or parent.type != "subscript_declaration":
            return 0
        return sum(child.type == "parameter" for child in parent.children)

    def params(self, fn) -> int:
        return self.java_params(fn) if self.rules.language == "java" else self.kotlin_swift_params(fn)

    def kotlin_swift_params(self, fn) -> int:
        kind = fn.type
        if kind in ("function_declaration", "secondary_constructor", "anonymous_function", "init_declaration"):
            lists = [child for child in fn.children if child.type == "function_value_parameters"]
            holder = lists[0] if lists else fn
            return sum(child.type == "parameter" for child in holder.children)
        if kind == "lambda_literal":
            return self.closure_params(fn)
        if kind == "setter":
            return int(any(child.type == "(" for child in fn.children))
        explicit = int(any(child.type == "simple_identifier" for child in fn.children))
        return self.owner_params(fn) + explicit

    def java_params(self, fn) -> int:
        """Declared parameters; a compact record constructor takes the record's components."""
        if fn.type == "lambda_expression":
            listed = fn.child_by_field_name("parameters")
            if listed is None:
                return 0
            return 1 if listed.type == "identifier" else len(_code_children(listed))
        holder = fn.parent.parent if fn.type == "compact_constructor_declaration" else fn
        lists = [child for child in holder.children if child.type == "formal_parameters"]
        return sum(child.type in _JAVA_PARAMETERS for child in lists[0].children) if lists else 0

    def closure_params(self, fn) -> int:
        if self.rules.language == "kt":
            listed = next((child for child in fn.children if child.type == "lambda_parameters"), None)
            return len(_code_children(listed)) if listed is not None else 0
        kind = fn.child_by_field_name("type")
        listed = next((c for c in kind.children if c.type == "lambda_function_type_parameters"), None) if kind else None
        return sum(child.type == "lambda_parameter" for child in listed.children) if listed is not None else 0

    def row(self, fn, file: str) -> FunctionMeasure:
        # The implicit getter of a subscript starts at its `{`; the row starts at the signature.
        span = fn.parent if fn.type == "computed_property" and fn.parent.type == "subscript_declaration" else fn
        return FunctionMeasure(
            file=file,
            name=self.qualified_name(fn),
            line=span.start_point[0] + 1,
            lines=span.end_point[0] - span.start_point[0] + 1,
            cc=self.complexity(fn),
            params=self.params(fn),
            depth=self.depth(fn),
        )

    def functions(self, root, file: str) -> list[FunctionMeasure]:
        """The measured functions; one that holds or sits in a region the grammar could not read is left out."""
        out: list[FunctionMeasure] = []
        stack = [root]
        while stack:
            node = stack.pop()
            if is_error(node):
                continue
            if self.is_function_like(node) and self.is_measured(node) and not node.has_error:
                out.append(self.row(node, file))
            stack.extend(reversed(node.children))
        return out


# --- Files ---------------------------------------------------------------------

def is_build_script(path: Path) -> bool:
    return path.name.lower().endswith(".gradle.kts")


def measure_tree(path: Path, source: bytes, rules: Rules) -> Parsed:
    root = grammars.parser(rules.language).parse(source).root_node
    file = _display(path)
    return Parsed(functions=_Tree(rules, is_build_script(path)).functions(root, file), unparsed=unparsed(root, file, rules.grammar))


def parse_files(files: list[Path], language_of) -> Parsed:
    """Measure Kotlin, Swift and Java files; `language_of` names each file's language."""
    parsed = Parsed(functions=[], unparsed=[])
    for path in files:
        found = measure_tree(path, read_bytes(path), RULES[language_of(path)])
        parsed.functions.extend(found.functions)
        parsed.unparsed.extend(found.unparsed)
    return parsed
