"""Wargame: Red Dragon `effetmap.xyz` Python 2.5 bytecode decompiler and compiler."""
from __future__ import annotations

import ast
import hashlib
import struct
import zlib
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

XYZ0_PY25_MAGIC_BE = b"\x0a\x0d\xf2\xb3"


@dataclass
class Py25Code:
    argcount: int
    nlocals: int
    stacksize: int
    flags: int
    code: bytes
    consts: Tuple[Any, ...]
    names: Tuple[str, ...]
    varnames: Tuple[str, ...]
    freevars: Tuple[str, ...]
    cellvars: Tuple[str, ...]
    filename: str
    name: str
    firstlineno: int
    lnotab: bytes | str


class Marshal25Reader:
    """Pure-Python 3 reader for Python 2.5 `marshal` streams."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.interned: List[str] = []

    def _read(self, n: int) -> bytes:
        res = self.data[self.pos : self.pos + n]
        self.pos += n
        return res

    def _u8(self) -> int:
        return self._read(1)[0]

    def _i32(self) -> int:
        return struct.unpack("<i", self._read(4))[0]

    def _i64(self) -> int:
        return struct.unpack("<q", self._read(8))[0]

    def read_obj(self) -> Any:
        t = chr(self._u8())
        if t in ("0", "N"):
            return None
        if t == "F":
            return False
        if t == "T":
            return True
        if t == "S":
            return StopIteration
        if t == ".":
            return Ellipsis
        if t == "i":
            return self._i32()
        if t == "I":
            return self._i64()
        if t == "f":
            return float(self._read(self._u8()).decode("ascii"))
        if t == "g":
            return struct.unpack("<d", self._read(8))[0]
        if t == "s":
            return self._read(self._i32()).decode("latin1")
        if t == "t":
            s = self._read(self._i32()).decode("latin1")
            self.interned.append(s)
            return s
        if t == "R":
            return self.interned[self._i32()]
        if t == "u":
            return self._read(self._i32()).decode("utf-8", errors="replace")
        if t == "(":
            return tuple(self.read_obj() for _ in range(self._i32()))
        if t == "[":
            return [self.read_obj() for _ in range(self._i32())]
        if t == "{":
            d: Dict[Any, Any] = {}
            while True:
                k = self.read_obj()
                if k is None and self.data[self.pos - 1 : self.pos] == b"0":
                    break
                d[k] = self.read_obj()
            return d
        if t == "l":
            n = self._i32()
            val = 0
            for i in range(abs(n)):
                val |= struct.unpack("<H", self._read(2))[0] << (15 * i)
            return -val if n < 0 else val
        if t == "c":
            argcount = self._i32()
            nlocals = self._i32()
            stacksize = self._i32()
            flags = self._i32()
            ct = chr(self._u8())
            code = self._read(self._i32())
            if ct == "t":
                self.interned.append(code.decode("latin1"))
            consts = self.read_obj()
            names = self.read_obj()
            varnames = self.read_obj()
            freevars = self.read_obj()
            cellvars = self.read_obj()
            filename = self.read_obj()
            name = self.read_obj()
            firstlineno = self._i32()
            lnotab = self.read_obj()
            return Py25Code(
                argcount, nlocals, stacksize, flags, code, consts, names, varnames,
                freevars, cellvars, filename, name, firstlineno, lnotab,
            )
        raise ValueError(f"Unknown Python 2.5 marshal tag {t!r}")


class Marshal25Writer:
    """Pure-Python 3 writer emitting Python 2.5 `marshal` streams."""

    def __init__(self) -> None:
        self.out = bytearray()
        self.intern_map: Dict[str, int] = {}

    def write_obj(self, obj: Any, intern_str: bool = False) -> None:
        if obj is None:
            self.out.append(ord("N"))
        elif obj is False:
            self.out.append(ord("F"))
        elif obj is True:
            self.out.append(ord("T"))
        elif isinstance(obj, int):
            if -2147483648 <= obj <= 2147483647:
                self.out.append(ord("i"))
                self.out.extend(struct.pack("<i", obj))
            else:
                sign = -1 if obj < 0 else 1
                v = abs(obj)
                digits: List[int] = []
                while v:
                    digits.append(v & 0x7FFF)
                    v >>= 15
                self.out.append(ord("l"))
                self.out.extend(struct.pack("<i", sign * len(digits)))
                for d in digits:
                    self.out.extend(struct.pack("<H", d))
        elif isinstance(obj, float):
            self.out.append(ord("g"))
            self.out.extend(struct.pack("<d", obj))
        elif isinstance(obj, bytes):
            self.out.append(ord("s"))
            self.out.extend(struct.pack("<i", len(obj)))
            self.out.extend(obj)
        elif isinstance(obj, str):
            raw = obj.encode("latin1")
            if intern_str:
                if obj in self.intern_map:
                    self.out.append(ord("R"))
                    self.out.extend(struct.pack("<i", self.intern_map[obj]))
                else:
                    self.intern_map[obj] = len(self.intern_map)
                    self.out.append(ord("t"))
                    self.out.extend(struct.pack("<i", len(raw)))
                    self.out.extend(raw)
            else:
                self.out.append(ord("s"))
                self.out.extend(struct.pack("<i", len(raw)))
                self.out.extend(raw)
        elif isinstance(obj, tuple):
            self.out.append(ord("("))
            self.out.extend(struct.pack("<i", len(obj)))
            for x in obj:
                self.write_obj(x, intern_str=intern_str)
        elif isinstance(obj, list):
            self.out.append(ord("["))
            self.out.extend(struct.pack("<i", len(obj)))
            for x in obj:
                self.write_obj(x)
        elif isinstance(obj, Py25Code):
            self.out.append(ord("c"))
            self.out.extend(struct.pack("<iiii", obj.argcount, obj.nlocals, obj.stacksize, obj.flags))
            self.write_obj(obj.code)
            self.write_obj(obj.consts)
            self.write_obj(obj.names, intern_str=True)
            self.write_obj(obj.varnames, intern_str=True)
            self.write_obj(obj.freevars, intern_str=True)
            self.write_obj(obj.cellvars, intern_str=True)
            self.write_obj(obj.filename)
            self.write_obj(obj.name, intern_str=True)
            self.out.extend(struct.pack("<i", obj.firstlineno))
            self.write_obj(obj.lnotab)
        else:
            raise TypeError(f"Unsupported marshal type: {type(obj)}")


def _decompile_code(co: Py25Code, indent: str = "") -> List[str]:
    lines: List[str] = []
    stack: List[Tuple[str, Any]] = []
    code = co.code
    i = 0

    def as_src(item: Tuple[str, Any]) -> str:
        return item[1] if item[0] == "EXPR" else repr(item[1])

    while i < len(code):
        op = code[i]
        arg = None
        if op >= 90:
            arg = code[i + 1] | (code[i + 2] << 8)
            i += 3
        else:
            i += 1

        if op == 1:  # POP_TOP
            lines.append(f"{indent}{as_src(stack.pop())}")
        elif op == 11:  # UNARY_NEGATIVE
            stack.append(("EXPR", f"-({as_src(stack.pop())})"))
        elif op == 100:  # LOAD_CONST
            stack.append(("CONST", co.consts[arg]))
        elif op in (101, 116):  # LOAD_NAME / LOAD_GLOBAL
            stack.append(("EXPR", co.names[arg]))
        elif op == 124:  # LOAD_FAST
            stack.append(("EXPR", co.varnames[arg]))
        elif op == 105:  # LOAD_ATTR
            obj = as_src(stack.pop())
            stack.append(("EXPR", f"{obj}.{co.names[arg]}"))
        elif op == 102:  # BUILD_TUPLE
            items = [as_src(stack.pop()) for _ in range(arg)][::-1]
            sfx = "," if len(items) == 1 else ""
            stack.append(("EXPR", "(" + ", ".join(items) + sfx + ")"))
        elif op == 103:  # BUILD_LIST
            items = [as_src(stack.pop()) for _ in range(arg)][::-1]
            if len(items) > 3 or sum(len(x) for x in items) > 90:
                inner = (",\n" + indent + "    ").join(items)
                stack.append(("EXPR", f"[\n{indent}    {inner}\n{indent}]"))
            else:
                stack.append(("EXPR", "[" + ", ".join(items) + "]"))
        elif op == 107:  # IMPORT_NAME
            stack.pop()  # fromlist
            stack.pop()  # level
            stack.append(("IMPORT", co.names[arg]))
        elif op == 90:  # STORE_NAME
            val = stack.pop()
            name = co.names[arg]
            if val[0] == "IMPORT":
                lines.append(f"{indent}import {val[1]}")
            elif val[0] == "FUNC":
                fn = val[1]
                args_s = ", ".join(fn.varnames[: fn.argcount])
                lines.append(f"\n{indent}def {name}({args_s}):")
                lines.extend(_decompile_code(fn, indent + "    "))
            else:
                lines.append(f"{indent}{name} = {as_src(val)}")
        elif op == 125:  # STORE_FAST
            val = stack.pop()
            name = co.varnames[arg]
            if val[0] == "IMPORT":
                lines.append(f"{indent}import {val[1]}")
            else:
                lines.append(f"{indent}{name} = {as_src(val)}")
        elif op == 91:  # DELETE_NAME
            lines.append(f"{indent}del {co.names[arg]}")
        elif op == 95:  # STORE_ATTR
            obj = as_src(stack.pop())
            val = as_src(stack.pop())
            lines.append(f"{indent}{obj}.{co.names[arg]} = {val}")
        elif op == 131:  # CALL_FUNCTION
            n_pos = arg & 0xFF
            n_kw = (arg >> 8) & 0xFF
            kws: List[str] = []
            for _ in range(n_kw):
                v = as_src(stack.pop())
                k = stack.pop()[1]
                kws.append(f"{k}={v}")
            kws.reverse()
            pos = [as_src(stack.pop()) for _ in range(n_pos)][::-1]
            fn_s = as_src(stack.pop())
            all_a = pos + kws
            if len(all_a) > 3 or sum(len(x) for x in all_a) > 85:
                inner = (",\n" + indent + "    ").join(all_a)
                stack.append(("EXPR", f"{fn_s}(\n{indent}    {inner}\n{indent})"))
            else:
                stack.append(("EXPR", f"{fn_s}({', '.join(all_a)})"))
        elif op == 132:  # MAKE_FUNCTION
            fn_co = stack.pop()[1]
            for _ in range(arg):
                stack.pop()
            stack.append(("FUNC", fn_co))
        elif op == 83:  # RETURN_VALUE
            val = stack.pop()
            if co.name != "<module>" or val[1] is not None:
                lines.append(f"{indent}return {as_src(val)}")
        else:
            raise ValueError(f"Unhandled Python 2.5 opcode {op} at offset {i}")

    return lines


def decompile_effetmap_xyz(xyz_bytes: bytes) -> str:
    """Decompile a `effetmap.xyz` (`XYZ0` + big-endian Py2.5 header + zlib + Py2.5 marshal) to Python source."""
    if len(xyz_bytes) < 28 or xyz_bytes[:4] != b"XYZ0":
        raise ValueError("Not an XYZ0 script container")
    if xyz_bytes[4:8] != XYZ0_PY25_MAGIC_BE:
        raise ValueError(f"Unexpected XYZ0 Python magic: {xyz_bytes[4:8].hex()}")
    uncomp_sz = struct.unpack_from(">I", xyz_bytes, 8)[0]
    raw = zlib.decompress(xyz_bytes[28:])
    if len(raw) != uncomp_sz:
        raise ValueError(f"XYZ0 decompressed length {len(raw)} != header {uncomp_sz}")
    co = Marshal25Reader(raw).read_obj()
    return f"# Decompiled from: {co.filename}\n" + "\n".join(_decompile_code(co)) + "\n"


def compile_effetmap_xyz(src_text: str, filename: str = "effetmap.py") -> bytes:
    """Compile declarative campaign Python source into a WarGame3.exe `effetmap.xyz` binary."""
    tree = ast.parse(src_text)

    def compile_block(
        stmts: List[ast.stmt],
        name: str = "<module>",
        argnames: Tuple[str, ...] = (),
        is_func: bool = False,
        firstlineno: int = 1,
    ) -> Py25Code:
        code = bytearray()
        consts: List[Any] = []
        const_map: Dict[Any, int] = {}
        names: List[str] = []
        name_map: Dict[str, int] = {}
        varnames = list(argnames)
        var_map = {v: i for i, v in enumerate(varnames)}

        if is_func:
            for st in stmts:
                if isinstance(st, ast.Assign):
                    for t in st.targets:
                        if isinstance(t, ast.Name) and t.id not in var_map:
                            var_map[t.id] = len(varnames)
                            varnames.append(t.id)
                elif isinstance(st, ast.Import):
                    for al in st.names:
                        bind = al.asname or al.name.split(".")[0]
                        if bind not in var_map:
                            var_map[bind] = len(varnames)
                            varnames.append(bind)

        def add_const(val: Any) -> int:
            key = ("code", id(val)) if isinstance(val, Py25Code) else (type(val), val)
            if key not in const_map:
                const_map[key] = len(consts)
                consts.append(val)
            return const_map[key]

        def add_name(s: str) -> int:
            if s not in name_map:
                name_map[s] = len(names)
                names.append(s)
            return name_map[s]

        def emit(op: int, arg: int | None = None) -> None:
            code.append(op)
            if arg is not None:
                code.extend(struct.pack("<H", arg))

        def emit_expr(node: ast.expr) -> None:
            if isinstance(node, ast.Constant):
                emit(100, add_const(node.value))
            elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
                if isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, (int, float)):
                    emit(100, add_const(-node.operand.value))
                else:
                    emit_expr(node.operand)
                    emit(11)
            elif isinstance(node, ast.Name):
                if is_func and node.id in var_map:
                    emit(124, var_map[node.id])
                elif is_func:
                    emit(116, add_name(node.id))
                else:
                    emit(101, add_name(node.id))
            elif isinstance(node, ast.Attribute):
                emit_expr(node.value)
                emit(105, add_name(node.attr))
            elif isinstance(node, ast.List):
                for el in node.elts:
                    emit_expr(el)
                emit(103, len(node.elts))
            elif isinstance(node, ast.Tuple):
                for el in node.elts:
                    emit_expr(el)
                emit(102, len(node.elts))
            elif isinstance(node, ast.Call):
                emit_expr(node.func)
                for a in node.args:
                    emit_expr(a)
                for kw in node.keywords:
                    assert kw.arg is not None
                    emit(100, add_const(kw.arg))
                    emit_expr(kw.value)
                emit(131, len(node.args) | (len(node.keywords) << 8))
            else:
                raise NotImplementedError(f"Unsupported expression in effetmap: {ast.dump(node)}")

        has_ret = False
        for st in stmts:
            if isinstance(st, ast.Import):
                for al in st.names:
                    emit(100, add_const(-1))
                    emit(100, add_const(None))
                    emit(107, add_name(al.name))
                    bind = al.asname or al.name.split(".")[0]
                    if is_func:
                        emit(125, var_map[bind])
                    else:
                        emit(90, add_name(bind))
            elif isinstance(st, ast.Assign):
                if len(st.targets) != 1:
                    raise NotImplementedError("Chained assignments not supported in effetmap")
                tgt = st.targets[0]
                emit_expr(st.value)
                if isinstance(tgt, ast.Name):
                    if is_func:
                        emit(125, var_map[tgt.id])
                    else:
                        emit(90, add_name(tgt.id))
                elif isinstance(tgt, ast.Attribute):
                    emit_expr(tgt.value)
                    emit(95, add_name(tgt.attr))
                else:
                    raise NotImplementedError(f"Unsupported assign target: {ast.dump(tgt)}")
            elif isinstance(st, ast.Delete):
                for tgt in st.targets:
                    if not isinstance(tgt, ast.Name):
                        raise NotImplementedError("Only simple name deletion supported")
                    emit(91, add_name(tgt.id))
            elif isinstance(st, ast.FunctionDef):
                fn_args = tuple(a.arg for a in st.args.args)
                fn_co = compile_block(st.body, name=st.name, argnames=fn_args, is_func=True, firstlineno=st.lineno)
                emit(100, add_const(fn_co))
                emit(132, 0)
                emit(90, add_name(st.name))
            elif isinstance(st, ast.Return):
                if st.value is not None:
                    emit_expr(st.value)
                else:
                    emit(100, add_const(None))
                emit(83)
                has_ret = True
            elif isinstance(st, ast.Expr):
                emit_expr(st.value)
                emit(1)
            else:
                raise NotImplementedError(f"Unsupported statement in effetmap: {ast.dump(st)}")

        if not has_ret:
            emit(100, add_const(None))
            emit(83)

        flags = 0x43 if is_func else 0x40
        return Py25Code(
            len(argnames), len(varnames), 64, flags, bytes(code), tuple(consts), tuple(names),
            tuple(varnames), (), (), filename, name, firstlineno, b"",
        )

    co = compile_block(tree.body)
    mw = Marshal25Writer()
    mw.write_obj(co)
    marshal_bytes = bytes(mw.out)
    src_md5 = hashlib.md5(src_text.encode("utf-8")).digest()
    z = zlib.compress(marshal_bytes, 6)
    return b"XYZ0" + XYZ0_PY25_MAGIC_BE + struct.pack(">I", len(marshal_bytes)) + src_md5 + z
