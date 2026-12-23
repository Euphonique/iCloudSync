"""List expressions that Python 3.8 evaluates at runtime and cannot handle:
builtin generics (list[int]), collections.abc generics (Mapping[str, x])
and X | Y unions of types. Annotations are skipped (they are strings with
`from __future__ import annotations`), and so are `if TYPE_CHECKING:` blocks."""
import ast
import os
import sys

BUILTIN_GENERICS = {"list", "tuple", "dict", "set", "frozenset", "type"}


class Finder(ast.NodeVisitor):
    def __init__(self, path, abc_names):
        self.path, self.abc = path, abc_names
        self.hits = []

    def _skip_ann(self, node):
        for f in ("annotation", "returns"):
            if hasattr(node, f):
                setattr(node, "_ann_" + f, getattr(node, f))

    def visit_If(self, node):
        t = node.test
        name = t.id if isinstance(t, ast.Name) else getattr(t, "attr", None)
        if name == "TYPE_CHECKING":
            for n in node.orelse:
                self.visit(n)
            return
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self.visit(node.value)

    def visit_arg(self, node):
        return

    def visit_FunctionDef(self, node):
        for d in node.decorator_list:
            self.visit(d)
        self.visit(node.args)
        for s in node.body:
            self.visit(s)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Subscript(self, node):
        v = node.value
        if isinstance(v, ast.Name) and (v.id in BUILTIN_GENERICS or v.id in self.abc):
            self.hits.append((node.lineno, "generic %s[...]" % v.id))
        if isinstance(v, ast.Attribute) and isinstance(v.value, ast.Attribute) and \
                getattr(v.value, "attr", "") == "abc":
            self.hits.append((node.lineno, "abc generic"))
        self.generic_visit(node)

    def visit_BinOp(self, node):
        if isinstance(node.op, ast.BitOr) and any(_typey(x) for x in (node.left, node.right)):
            self.hits.append((node.lineno, "X | Y union"))
        self.generic_visit(node)


def _typey(n):
    if isinstance(n, ast.Constant) and n.value is None:
        return True
    if isinstance(n, ast.Name) and n.id in {"str", "bytes", "int", "float", "bool", "None"}:
        return True
    if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "typing":
        return True
    if isinstance(n, ast.Subscript):
        return True
    return False


for root in sys.argv[1:]:
    for d, _, files in os.walk(root):
        for f in files:
            if not f.endswith(".py") or "emscripten" in d:
                continue
            p = os.path.join(d, f)
            tree = ast.parse(open(p, encoding="utf-8").read())
            abc = set()
            for n in ast.walk(tree):
                if isinstance(n, ast.ImportFrom) and n.module == "collections.abc":
                    abc |= {a.asname or a.name for a in n.names}
            fi = Finder(p, abc)
            fi.visit(tree)
            for line, what in sorted(set(fi.hits)):
                print("%s:%d %s" % (p, line, what))
