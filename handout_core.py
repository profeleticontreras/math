# -*- coding: utf-8 -*-
"""
handout_core.py -- Canelita Handout Generator
Courses: MAT 3A Calculus 1, MAT 5 Differential Equations, MAT 3B Calculus 2, and STAT C1000 Statistics (course-scoped S-codes).

Handout versions (Standards Based Quests requirements):
  Preparation          readiness check; the ONLY version with an answer key
  Quest 1, Version 2, 3  MET / NOT MET YET (circled by hand) inside the standard box;
                       Versions 2 and 3 add Attempt and "Ticket Reassessment Completed: YES / NO"
  Reassessment Ticket  completed and brought on the day a student reassesses

Every problem is skill, conceptual, or interpretation, tied to a randomly
chosen subskill of the selected standard.

Pipeline for one handout:
  1. write the problems (Claude, with a calculator tool to check numbers)
  2. independent review (Claude, with the calculator): math, scope, realism
  3. targeted repair of confirmed errors, then re-review (bounded)
  4. LaTeX compile check and repair of any problem that doesn't typeset
  5. layout: Preparation answer space fitted to two question pages
  6. PDF (+ page images for preview)
No Streamlit code lives here.
"""
import ast
import glob
import json
import math
import os
import pathlib
import queue
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

APP_DIR = pathlib.Path(__file__).resolve().parent
MODEL = "claude-sonnet-5-5"          # same model the tutor uses
MAX_TOKENS = 16000
MAX_CALC_ROUNDS = 3                  # calculator turns per Claude call (checks are batched)
MAX_REVIEW_ROUNDS = 2                # review -> repair cycles per handout

# ------------------------------------------------------------------
# Courses and standards
# ------------------------------------------------------------------
COURSES = {
    "calc1": {"code": "MAT 3A", "name": "Calculus 1", "textbook": "Active Calculus",
              "file": "handout_standards.json"},
    "diffeq": {"code": "MAT 5", "name": "Differential Equations", "textbook": "MyOpenMath",
               "file": "handout_standards_diffeq.json"},
    "calc2": {"code": "MAT 3B", "name": "Calculus 2", "textbook": "Active Calculus",
              "file": "handout_standards_calc2.json"},
    "stats": {"code": "STAT C1000", "name": "Introduction to Statistics", "textbook": "Statway College",
              "file": "handout_standards_stats.json", "functions": False,
              "note": ("This is an introductory statistics course with no calculus. Build problems on realistic "
                       "data sets, summary statistics, study descriptions, or technology output shown as a table. "
                       "Ignore the function-mix rule and any function family. Keep algebra at the "
                       "intermediate-algebra level, and give any critical value or P-value a student would need "
                       "technology or a table to find.")},
}
# Course-specific scope reminders (on top of the general "this standard only" rule)
GEOMETRY_NOTE = ("GEOMETRY ONLY. Find areas and integrals with known geometric shapes: rectangles, triangles, "
                 "trapezoids, circles, semicircles, and quarter circles, on graphs and for formulas such as linear "
                 "functions and sqrt(r^2 - x^2). Count regions below the x-axis as negative. Use ONLY functions "
                 "whose graphs are line segments or circular arcs, or tables of realistic data. Never use "
                 "logarithmic, exponential, trigonometric, or other curves, and ignore the function-mix rule. "
                 "No problem or solution may use an antiderivative, the Fundamental Theorem, integration by parts, "
                 "or any integration technique (those come in S-21 and later). If a problem needs one, "
                 "replace the whole problem with a geometric one.")
GEOMETRY = {"calc1": {"S-19", "S-20"}}
GEOMETRY_FAMILIES = ["linear", "piecewise linear (straight segments)", "semicircle or quarter circle",
                     "piecewise linear with a semicircle"]


def is_geometry(course, std):
    return bool(course) and std.get("code") in GEOMETRY.get(course, ())
SCOPE_NOTES = {
    "calc1": {**{n: "Do not require the chain rule (taught in S-11)." for n in range(1, 11)},
              19: GEOMETRY_NOTE, 20: GEOMETRY_NOTE},
    "diffeq": {},
    "calc2": {},
    "stats": {},
}


def course_available(course):
    return (APP_DIR / COURSES[course]["file"]).exists()


def load_standards(course="calc1"):
    """Course catalog: list of {code, title, sections, description, subskills}."""
    return json.loads((APP_DIR / COURSES[course]["file"]).read_text(encoding="utf-8"))


# ------------------------------------------------------------------
# Versions, labels, instructions
# ------------------------------------------------------------------
QUESTION_TYPES = ["skill", "conceptual", "interpretation"]


QUEST_COUNTS = {"skill": 3, "conceptual": 2, "interpretation": 1}          # Quests
DOUBLE_COUNTS = {t: 2 * n for t, n in QUEST_COUNTS.items()}                # Preparation, Reassessment Ticket


def counts_for(n):
    """Default problem counts per type. n may be a version name, a dict (returned as is), or a multiple
    of the Quest mix (1 = Quest: 3 skill, 2 conceptual, 1 interpretation; 2 = Preparation / Ticket)."""
    if isinstance(n, dict):
        return n
    if isinstance(n, str):
        n = 1 if n in QUESTS or n == SUMMATIVE else 2
    return {t: k * int(n) for t, k in QUEST_COUNTS.items()}
VERSIONS = ["preparation", "quest1", "quest2", "quest3", "ticket"]
QUESTS = ("quest1", "quest2", "quest3")
SUMMATIVE = "summative"   # several standards in one instructor-only assessment; not in VERSIONS
DEFAULT_COUNTS = {"preparation": 2, "quest1": 1, "quest2": 1, "quest3": 1, "ticket": 2}   # multiples of QUEST_COUNTS
TITLE_ALIGN = {"preparation": "l", "ticket": "r"}          # Quests are centered
QUESTION_SPACE_IN = 1.0     # answer space after a question without parts (inches)
PART_SPACE_IN = 0.5         # answer space after each lettered part (inches)

LABELS = {
    "en": {
        "preparation": "Preparation", "quest1": "Quest 1", "quest2": "Quest Version 2",
        "quest3": "Quest Version 3", "ticket": "Reassessment Ticket", "summative": "Summative Assessment",
        "skill": "Skill", "conceptual": "Conceptual", "interpretation": "Interpretation",
        "skill_desc": "Carry out the computation or procedure.",
        "conceptual_desc": "Explain the idea behind the mathematics.",
        "interpretation_desc": "Explain what the mathematics means in context.",
        "tag_skill": "S", "tag_conceptual": "C", "tag_interpretation": "I",
        "part": "Part", "name": "Name", "date": "Date", "section": "Section",
        "instructions": "Instructions", "page": "Page", "of": "of",
        "pass": "MET", "retake": "NOT MET YET", "attempt": "Attempt", "yes": "YES", "no": "NO",
        "ticket_done": "Ticket Reassessment Completed",
        "key": "Answer Key", "problem": "Problem", "answer": "Answer", "sec": "Sec.",
        "bank": "Word bank", "frame": "Sentence frame",
        "frame_dir": "Write a full paragraph that solves the problem. Use the sentence frame and the word bank, and show your work.",
    },
    "es": {
        "preparation": "Preparación", "quest1": "Quest 1", "quest2": "Quest versión 2",
        "quest3": "Quest versión 3", "ticket": "Ticket de reevaluación", "summative": "Evaluación sumativa",
        "skill": "Habilidad", "conceptual": "Conceptual", "interpretation": "Interpretación",
        "skill_desc": "Realiza el cálculo o el procedimiento.",
        "conceptual_desc": "Explica la idea detrás de las matemáticas.",
        "interpretation_desc": "Explica qué significan las matemáticas en el contexto.",
        "tag_skill": "H", "tag_conceptual": "C", "tag_interpretation": "I",
        "part": "Parte", "name": "Nombre", "date": "Fecha", "section": "Sección",
        "instructions": "Instrucciones", "page": "Página", "of": "de",
        "pass": "LOGRADO", "retake": "AÚN NO LOGRADO", "attempt": "Intento", "yes": "SÍ", "no": "NO",
        "ticket_done": "Ticket completado",
        "key": "Clave de respuestas", "problem": "Problema", "answer": "Respuesta", "sec": "Secc.",
        "bank": "Banco de palabras", "frame": "Estructura de oraciones",
        "frame_dir": "Escribe un párrafo completo que resuelva el problema. Usa la estructura de oraciones y el banco de palabras, y muestra tu trabajo.",
    },
}

INSTRUCTIONS = {
    (lang, k): text
    for k in ("quest", "preparation", "ticket")
    for lang, text in (
        ("en", "This is your chance to show me what you know. Show all your work so I can follow your "
               "thinking, and be ready to explain any step out loud."),
        ("es", "Esta es tu oportunidad de mostrarme lo que sabes. Escribe todo tu trabajo para que pueda "
               "seguir tu razonamiento, y prepárate para explicar cualquier paso en voz alta."),
    )
}


def kind(version):
    return "quest" if version in QUESTS or version == SUMMATIVE else version


def default_instructions(lang, version):
    return INSTRUCTIONS[(lang, kind(version))]


# ------------------------------------------------------------------
# Planning: which subskill (and application context) each problem targets
# ------------------------------------------------------------------
CONTEXT_FAMILIES = [
    "college life (campus services, transportation, events, or student budgets)",
    "a fictional social-media, streaming, or app scenario",
    "STEM careers (engineering, ecology, medicine, data science, or renewable energy)",
    "work and community on California's Central Coast (agriculture, small business, health care, or public services)",
    "community-centered math (a community garden, a local clinic, public-transit access, air- or water-quality monitoring, a family business) where people use math to make decisions that benefit their community",
]

# Names from many cultures and genders, used only when a problem needs a person.
NAME_POOL = [
    "Ximena", "Mateo", "Valeria", "Diego", "Camila", "Joaquín", "Lucía", "Andrés", "Itzel", "Marisol",
    "Jada", "Malik", "Imani", "Darius", "Amara", "Kwame", "Zainab", "Tariq",
    "Mei", "Kenji", "Ji-woo", "Minh", "Linh", "Hiroshi", "Priya", "Arjun", "Anika", "Rohan",
    "Layla", "Omar", "Yasmin", "Karim", "Leilani", "Kai", "Malia", "Tavita",
    "Andrea", "Jomar", "Rizalyn", "Emma", "Owen", "Hannah", "Liam", "Nadia", "Sofía", "Elijah",
    "Alex", "Jordan", "Sam", "River", "Taylor",
    "Renata", "Esteban", "Paloma", "Rafael", "Daniela", "Emiliano", "Citlali", "Gael",
    "Aaliyah", "Terrence", "Nia", "Jamal", "Folasade", "Chidi", "Amina", "Samir",
    "Hana", "Takeshi", "Soo-ah", "Jin", "Thuy", "Bao", "Meera", "Vikram", "Deepa", "Kiran",
    "Farah", "Yusuf", "Soraya", "Hamid", "Noelani", "Keanu", "Sina", "Lani",
    "Marisa", "Paolo", "Carmela", "Noah", "Ingrid", "Mateusz", "Clara", "Theo", "Maya", "Quinn",
    "Avery", "Morgan", "Rowan", "Sage", "Eden", "Ana", "Bruno", "Elena", "Tomás", "Violeta",
]


def pick_names(rng=random, k=4, exclude=()):
    """k distinct names, none in `exclude`."""
    taken = {x.lower() for x in exclude}
    pool = [n for n in NAME_POOL if n.lower() not in taken] or NAME_POOL[:]
    return rng.sample(pool, min(k, len(pool)))


def names_in_use(problems):
    """Pool names that already appear in the given problems' text."""
    text = " ".join(" ".join([p.get("statement", ""), p.get("answer", ""), p.get("solution", "")]
                             + list(p.get("parts", []))) for p in problems)
    return [n for n in NAME_POOL if re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", text)]


FUNCTION_FAMILIES = ["polynomial", "exponential", "trigonometric", "logarithmic"]


def plan_problems(std, counts, rng=random, graph_k=None, course=None):
    """Pick subskills at random for each question type; within a type they
    don't repeat until every subskill has been used."""
    counts = counts_for(counts)
    slots, n_sub = [], len(std["subskills"])
    contexts = CONTEXT_FAMILIES[:]
    rng.shuffle(contexts)
    ctx_i = 0
    for qtype in QUESTION_TYPES:
        n, picks = int(counts.get(qtype, 0)), []
        while len(picks) < n:
            batch = list(range(n_sub))
            rng.shuffle(batch)
            picks.extend(batch)
        for i in sorted(picks[:n]):
            slot = {"type": qtype, "subskill_code": f"{std['code']}.{i + 1}",
                    "subskill": std["subskills"][i]}
            if qtype == "interpretation":
                slot["context"] = contexts[ctx_i % len(contexts)]
                ctx_i += 1
            slots.append(slot)
    for k, s in enumerate(slots, 1):
        s["id"] = k
    fams = []
    while len(fams) < len(slots):  # every family used before any repeats
        batch = (GEOMETRY_FAMILIES if is_geometry(course, std) else FUNCTION_FAMILIES)[:]
        rng.shuffle(batch)
        fams += batch
    for s, f in zip(slots, fams):
        s["function"] = f
    assign_quick(slots, rng)
    if is_accumulation(course, std):
        assign_graph(slots, rng, k=math.ceil(len(slots) * ACCUMULATION_SHARE), modes_list=ACCUMULATION_MODES)
    else:
        assign_graph(slots, rng, k=graph_k)
    assign_simple(slots, rng)
    return slots


QUICK_FORMATS = ["mc", "blank", "match"]
QUICK_NAMES = {"mc": "multiple choice", "blank": "sentence frame and word bank (written paragraph)", "match": "matching"}
QUICK_SHARE = 1 / 3          # about a third of the problems are quick-answer


def assign_quick(slots, rng=random, share=QUICK_SHARE):
    """Mark about `share` of the slots as quick-answer (multiple choice, fill in the blank with a
    word bank, or matching), spread across the question types and mixing the three formats."""
    k = int(len(slots) * share + 0.5)
    if k <= 0:
        return slots
    by_type = {}
    for sl in slots:
        by_type.setdefault(sl["type"], []).append(sl)
    for lst in by_type.values():
        rng.shuffle(lst)
    order = list(by_type)
    rng.shuffle(order)
    chosen = []
    while len(chosen) < k:
        for t in order:
            if by_type[t] and len(chosen) < k:
                chosen.append(by_type[t].pop())
    fmts = []
    while len(fmts) < len(chosen):
        batch = QUICK_FORMATS[:]
        rng.shuffle(batch)
        fmts += batch
    for sl, f in zip(chosen, fmts):
        sl["quick"] = f
    return slots


SIMPLE_SHARE = 0.5           # about half of the skill problems that are not quick-answer or graph are short routine lists


def assign_simple(slots, rng=random, share=SIMPLE_SHARE):
    """Mark about `share` of the plain skill slots (not quick-answer, not graph) as short routine
    problems: a one-line instruction with two or three one-step parts, as on the MAT 3A sample final."""
    cand = [sl for sl in slots if sl["type"] == "skill" and not sl.get("quick") and not sl.get("graph")]
    rng.shuffle(cand)
    for sl in cand[:int(len(cand) * share + 0.5)]:
        sl["simple"] = True
    return slots


SIMPLE_GUIDE = (
    "Simple skill slots (marked SIMPLE). Short routine practice, like a quick-check item on a final exam. "
    "Write a one-line instruction (for example \"Differentiate.\", \"Evaluate each limit.\", \"Find each "
    "antiderivative.\") followed by 2 or 3 short <part> items, each a bare expression or one-step task on the "
    "slot's subskill, with no story and no context. The parts differ in form (for example a sum, a product, "
    "a composition) so no two parts repeat the same step. Use the standard block, with the instruction in "
    "<statement>, and give each part's answer and a brief worked solution.")


GRAPH_SHARE = (0.0, 0.30)     # at most 30% of the problems revolve around a graph, and only where one is realistic
GRAPH_WORDS = re.compile(r"graph|table|tangent|secant|slope|sketch|concav|inflection|increas|decreas|"
                         r"monoton|extrem|riemann|net area|rate of change|tabular|data|continu|discontinu|limit", re.I)


def graph_eligible(sl):
    """A slot may get a graph or table only when its subskill is about reading, sketching, or using one."""
    return bool(GRAPH_WORDS.search(sl.get("subskill", "")))
GRAPH_MODES = ["build", "read", "interpret", "use", "table", "accumulate"]
# Accumulation standards (Calculus 1): about half the problems use a graph or table, and most of those ask
# the student to estimate an area or the value of an antiderivative from it; the rest use function notation.
ACCUMULATION = {"calc1": {"S-19", "S-20", "S-21"}}
ACCUMULATION_SHARE = 0.5
ACCUMULATION_MODES = ["accumulate", "accumulate", "table", "use", "accumulate", "read"]


def is_accumulation(course, std):
    return bool(course) and std.get("code") in ACCUMULATION.get(course, ())


GRAPH_GUIDE = {
    "accumulate": "ACCUMULATE from a graph or table: draw a graph of f like those in a textbook (straight segments "
                  "with integer corner points, plus a semicircle or quarter circle, with the regions above and "
                  "below the x-axis) or give a table of realistic data with units (a rate such as gallons per "
                  "minute or tons per week at evenly spaced times), and ask the student to estimate or find an "
                  "area, an integral, or the value of an antiderivative F(x) = the integral of f from a to x "
                  "(by geometry, counting squares, or a Riemann sum). Choose coordinates so that every area "
                  "can be found exactly or estimated with a stated tolerance.",
    "build": "BUILD a graph: give labeled, scaled, blank axes (a pgfplots grid with NO curve) and the data, table, "
             "equation, or description to graph; the student plots or sketches it. Never draw the answer.",
    "read": "READ a graph: draw a graph and ask the student to read values, intervals, intercepts, slopes, or "
            "features from it.",
    "interpret": "INTERPRET a graph: draw a graph of a real situation and ask what its features (slope, "
                 "maximum, intercept, increasing/decreasing, concavity) mean in context, with units.",
    "table": "TABLE: give a table of values (and, where it helps, the matching graph or equation) and ask the "
             "student to read it, complete it, connect it to a graph or formula, or use it to estimate a rate "
             "or total.",
    "use": "USE a graph: draw a graph and ask the student to use it to estimate, compute, compare, or decide "
           "something (an estimated rate, a total, a best choice, a solution), showing the reasoning.",
}


def assign_graph(slots, rng=random, share=GRAPH_SHARE, k=None, modes_list=None):
    """Rule, not a category: 20-40% of the problems of ANY type, standard, and handout revolve around a
    graph or table (build, read, interpret, or use it), spread across the types, favoring slots that are
    not quick-answer, and mixing the modes."""
    n = len(slots)
    if n == 0:
        return slots
    if k is None:
        lo, hi = math.ceil(n * share[0] - 1e-9), int(n * share[1] + 1e-9)
        k = rng.randint(lo, hi) if lo <= hi else 0
    pool = slots if modes_list else [sl for sl in slots if graph_eligible(sl)]   # accumulation keeps its own rule
    k = min(k, len(pool))
    if k <= 0:
        return slots
    by_type = {}
    for sl in sorted(pool, key=lambda s: bool(s.get("quick"))):   # non-quick first
        by_type.setdefault(sl["type"], []).append(sl)
    for lst in by_type.values():
        lst.sort(key=lambda s: (bool(s.get("quick")), rng.random()))
    order = list(by_type)
    rng.shuffle(order)
    chosen, i = [], 0
    while len(chosen) < k and any(by_type.values()):
        t = order[i % len(order)]
        i += 1
        if by_type[t]:
            chosen.append(by_type[t].pop(0))
    modes = []
    while len(modes) < len(chosen):
        batch = (modes_list or [m for m in GRAPH_MODES if m != "accumulate"])[:]
        rng.shuffle(batch)
        modes += batch
    for sl, m in zip(chosen, modes):
        sl["graph"] = m
    return slots


# ------------------------------------------------------------------
# Calculator tool (restricted arithmetic evaluator)
# ------------------------------------------------------------------
CALC_TOOL = {
    "name": "calculator",
    "description": (
        "Evaluate arithmetic. Exact for fractions and decimals; numeric for functions. "
        "Put several expressions on separate lines or separate them with semicolons. "
        "You may assign variables (t=8; 2*t**3-15*t**2+24*t+5). Supports + - * / ** ^ ( ), "
        "sqrt, exp, ln, log (natural), log10, sin, cos, tan, asin, acos, atan, sinh, cosh, "
        "abs, floor, ceil, round, pi, e."),
    "input_schema": {"type": "object",
                     "properties": {"expressions": {"type": "string"}},
                     "required": ["expressions"]},
}
_FUNCS = {"sqrt": math.sqrt, "exp": math.exp, "ln": math.log, "log": math.log,
          "log10": math.log10, "sin": math.sin, "cos": math.cos, "tan": math.tan,
          "asin": math.asin, "acos": math.acos, "atan": math.atan, "sinh": math.sinh,
          "cosh": math.cosh, "abs": abs, "floor": math.floor, "ceil": math.ceil, "round": round}
_CONSTS = {"pi": math.pi, "e": math.e}


def _num(v):
    if isinstance(v, Fraction) and (abs(v.numerator).bit_length() > 4000 or v.denominator.bit_length() > 4000):
        return float(v)
    return v


def _ev(node, env):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return Fraction(node.value) if isinstance(node.value, int) else Fraction(repr(node.value))
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in _CONSTS:
            return _CONSTS[node.id]
        raise ValueError(f"unknown name {node.id}")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _ev(node.operand, env)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp):
        a, b = _ev(node.left, env), _ev(node.right, env)
        op = node.op
        if isinstance(op, ast.Add):
            return _num(a + b)
        if isinstance(op, ast.Sub):
            return _num(a - b)
        if isinstance(op, ast.Mult):
            return _num(a * b)
        if isinstance(op, ast.Div):
            if b == 0:
                raise ZeroDivisionError("division by zero")
            return _num(a / b)
        if isinstance(op, ast.Mod):
            return _num(a % b)
        if isinstance(op, ast.Pow):
            if isinstance(a, Fraction) and isinstance(b, Fraction) and b.denominator == 1 and abs(b) <= 200:
                if a == 0 and b < 0:
                    raise ZeroDivisionError("0 to a negative power")
                return _num(a ** int(b))
            fa, fb = float(a), float(b)
            if abs(fb) > 1000:
                raise ValueError("exponent too large")
            r = fa ** fb
            if isinstance(r, complex):
                raise ValueError("result is not a real number")
            return r
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
        args = [float(_ev(a, env)) for a in node.args]
        return _FUNCS[node.func.id](*args)
    raise ValueError("unsupported expression")


def _fmt(v):
    if isinstance(v, Fraction):
        if v.denominator == 1:
            return str(v.numerator)
        return f"{v.numerator}/{v.denominator} ≈ {float(v):.10g}"
    return f"{v:.10g}"


def calculate(text):
    env, out = {}, []
    for expr in re.split(r"[;\n]", str(text))[:80]:
        expr = expr.strip()
        if not expr:
            continue
        shown = expr
        try:
            if len(expr) > 400:
                raise ValueError("expression too long")
            expr = expr.replace("^", "**").replace("\u2212", "-").replace("\u00b7", "*")
            stmt = ast.parse(expr, mode="exec").body[0]
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                val = _ev(stmt.value, env)
                env[stmt.targets[0].id] = val
            elif isinstance(stmt, ast.Expr):
                val = _ev(stmt.value, env)
            else:
                raise ValueError("unsupported statement")
            out.append(f"{shown} = {_fmt(val)}")
        except Exception as exc:  # noqa: BLE001 -- report to the model, don't crash
            out.append(f"{shown} -> error: {exc}")
    return "\n".join(out) or "no expressions"


def _blocks_to_dicts(content):
    out = []
    for b in content:
        if b.type == "text":
            out.append({"type": "text", "text": b.text})
        elif b.type == "tool_use":
            out.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input})
    return out


def call_claude(client, prompt, max_tokens=MAX_TOKENS, calculator=True):
    """One bounded conversation. With the calculator, Claude may check numbers for up
    to MAX_CALC_ROUNDS turns; the last turn must produce text. Completed calculator
    work is kept if the reply comes back empty. Returns (text, stop_reason)."""
    messages = [{"role": "user", "content": prompt}]
    nudged = False
    if hasattr(client, "with_options"):  # wait and retry on rate limits instead of failing
        client = client.with_options(max_retries=6)
    for rnd in range(MAX_CALC_ROUNDS + 2):
        kwargs = {"model": MODEL, "max_tokens": max_tokens, "messages": messages}
        if calculator:
            kwargs["tools"] = [CALC_TOOL]
            if rnd >= MAX_CALC_ROUNDS:
                kwargs["tool_choice"] = {"type": "none"}
        resp = client.messages.create(**kwargs)
        messages.append({"role": "assistant", "content": _blocks_to_dicts(resp.content)})
        if resp.stop_reason == "tool_use":
            results = [{"type": "tool_result", "tool_use_id": b.id,
                        "content": calculate((b.input or {}).get("expressions", ""))}
                       for b in resp.content if b.type == "tool_use"]
            messages.append({"role": "user", "content": results})
            continue
        text = "".join(b.text for b in resp.content if b.type == "text")
        if text.strip() or nudged:
            return text, resp.stop_reason
        nudged = True  # empty reply: keep the calculator work and ask for the output
        messages.append({"role": "user", "content": "Now write the final output in the required format."})
    return "", "max_rounds"


# ------------------------------------------------------------------
# Prompts
# ------------------------------------------------------------------
SAME_PROBLEMS = ("Every handout type (Preparation, Quest, Reassessment Ticket, Summative) uses the same kinds of "
                 "problems: the same formats, wording style, difficulty, and mix of short routine items, "
                 "multi-part problems, graph/table problems, and applications, so that practice feels like the "
                 "real assessment. Only the functions, numbers, and contexts change between handouts. ")

HANDOUT_PURPOSE = {
    "preparation": ("a PREPARATION: practice students complete before the Quest. " + SAME_PROBLEMS +
                    "Students receive the answer key, so every solution must be complete, step by "
                    "step, and written to teach."),
    "quest": ("a QUEST: an in-class assessment of the standard. " + SAME_PROBLEMS +
              "Problems must be fair, unambiguous, and at the level of a typical exam question, with no "
              "trick questions. No key is printed; solutions are kept only for checking."),
    "ticket": ("a REASSESSMENT TICKET: work students complete and bring on the day they "
               "reassess. " + SAME_PROBLEMS + "Same difficulty as a Quest, with fresh functions, "
               "numbers, and contexts."),
}

TYPE_GUIDE = {
    "skill": ("SKILL: carry out the computation or procedure the subskill names (evaluate, "
              "differentiate, solve, set up). It has a definite final answer."),
    "conceptual": ("CONCEPTUAL: test understanding of why or what, not only how. For example: "
                   "explain a definition or theorem in your own words, decide true or false and "
                   "justify, find and fix an error in sample student work, compare two ideas, or "
                   "predict a result without computing. It has a clear expected answer that can "
                   "be graded. When showing a classmate's mistake, frame it respectfully as part of learning."),
    "interpretation": ("INTERPRETATION: ask for interpretation only where the subskill supports a realistic meaning (a real application or the meaning within the mathematics); never force a story or an artificial question about what a result means. Students compute and then explain "
                       "what a result means: units, the meaning of a sign or value in context, "
                       "information read from a table or graph, or whether a result is "
                       "reasonable. Ask for interpretations in complete sentences with units."),
}

QUALITY_RULES = r"""QUESTION CONSTRUCTION
- Assess only the selected standard. Earlier standards may be used as prerequisites. Later standards must never become the assessment target or a required solution method, unless this standard cannot be done without that technique.
- Give shared information once, in the question stem. Put each distinct task in its own lettered part.
- Keep rounding and units reminders with the calculation they apply to.
- Do not repeat rules, formulas, definitions, or interpretation requests across parts.
- If students must state a rule or formula, do not give it away in the question.
- Do not supply unnecessary precomputed values when a function is given; ask students to evaluate and interpret instead.
- Be concise. Keep every problem as short as it can be while staying clear: one short sentence of context at most (none for routine skill items), then the givens and the task. No backstory, scene-setting, filler, or repeated information.
- Build the direction into the statement. Begin with a plain imperative that says what to do (Differentiate. Evaluate each limit. Find the average velocity on [1, 9]. Sketch...), and fold any needed information (units, rounding, method, form of the answer) into that sentence. Do not add bracketed or parenthetical labels, topic tags, or hints such as "(chain rule)", "(Skill)", or "[Derivative at a point]", and do not restate what the problem tests.
- Function mix: unless the scope note below limits the functions, or the subskill or standard requires a particular kind of function, use the assigned function family (polynomial, exponential, trigonometric, or logarithmic) for the slot. If the family does not fit the subskill, use the nearest family the standard and earlier standards allow. Use these families in both pure-math problems and applications. Keep applications realistic for the family chosen.
- Keep complete equations together. Display long equations instead of splitting an equality or fraction across text lines.

CULTURALLY RELEVANT AND AFFIRMING (very important; follows Hartnell College's Equity-Minded Rubric)
- Connect each application to the lived experiences, jobs, families, communities, and career goals of California community college students, many of them Latine, first-generation, multilingual, working, commuting, and caring for family. Show these realities with respect and agency, never as hardships to pity.
- Asset-based framing: show people using their strengths (bilingual skills, family knowledge, community networks, work experience, persistence) and making decisions. No deficit narratives: never make poverty, debt trouble, immigration or citizenship status, crime, disability, mental health, body size, or housing insecurity the "story" of a problem.
- Representation: when a problem needs a person, use only names from the list provided for this problem, and use each name once. A name must never appear in more than one problem on the handout; many problems need no named person. Across the handout, show women, men, and nonbinary people (they/them is fine) of many backgrounds as engineers, scientists, nurses, farmers, business owners, data analysts, and students. Show varied families and multilingual people naturally, without making identity the topic.
- Never tie a name or culture to a stereotyped job, food, accent, income level, or behavior. Avoid language that triggers stereotype threat, such as suggesting a group is "bad at math."
- Mistakes are part of learning: when a problem shows a classmate's work with an error, frame it respectfully ("Jordan's first attempt...") and ask students to help improve it; never mock or shame the person.
- Use communal, inclusive language where natural (we, our community). Contexts may highlight how math helps communities make fair, informed decisions; keep the focus on agency and solutions.
- Avoid upsetting or exclusionary topics: violence, weapons, policing, gambling, alcohol or drugs, dieting or weight loss, injuries, disasters with casualties, and hobbies that assume wealth (yachts, golf, skiing, luxury travel).
- A student should not need specialized cultural, sports, or insider knowledge to understand the situation.

COMMON-SENSE NUMBERS (very important)
- Before writing any money or quantity, estimate its everyday ballpark, then make sure the given values and every result fall in that range.
- Money must be predictable with common sense: realistic current California prices, wages, fees, and revenues for the situation (a concert ticket brings in tens of dollars, not thousands; a campus coffee costs a few dollars). Marginal revenue or cost per item must be close to a realistic price for one item.
- Counts of people or objects are whole numbers; speeds, temperatures, times, distances, concentrations, and growth rates stay within real-world ranges for the situation.
- A student who estimates first should be able to predict roughly what the answer will be.

APPLICATIONS AND REALISM (realism is part of correctness)
- Vary contexts. Use the context family assigned to each interpretation slot only when it makes a realistic, meaningful setting for the subskill; if it does not, choose a realistic setting that does, or ask for the meaning of the result in terms of the function itself (no forced story). Never use a phone-battery scenario.
- Contexts are fictional. Do not claim a model describes real platform earnings, current trends, or real measurements. No real people or brand names.
- State sensible units and a plausible working domain. Keep scenario duration, time units, and the mathematical domain consistent.
- Check magnitudes, signs, rates, endpoints, and interior extrema. Revenue, counts, concentrations, and other nonnegative levels must stay nonnegative on the working domain. Negative rates can be valid; distinguish levels from rates, and revenue from profit or loss.
- Explain any jump with a credible mechanism (a fee policy, a discrete transfer, a sensor recalibration). Never invent unexplained physical jumps.
- Do not move numerical constants into an unrelated context or unit system.
- Interpretation results must be believable so students can trust their own work. After computing, check the value, sign, and units against everyday experience; if a correct computation gives a surprising value, change the givens until the result is realistic. Make every answer choice, word-bank word, and matching option realistic in the context too.
- When an interpretation problem asks for the units or the meaning of a derivative or other rate, write one sentence that names the input and output quantities with their units (for example, "Let $t$ be the time in hours and $B(t)$ the charge in percent.") and put that whole sentence in \textbf{...}. Bold only that sentence. Do the same in quick-answer interpretation items about a rate.

ROUNDING AND UNITS
- Keep full precision during calculations. Round only final requested approximations, to three decimal places unless the problem says otherwise; money to the nearest cent.
- Respect exact-answer requests and any precision a problem specifies.
- Do not attach physical units to a dimensionless answer.

GRAPHS (use one only when a student would realistically use a graph or table for this task; never add one to make a problem look richer. A slot marked GRAPH is a suggestion, not a requirement. Otherwise only when the standard calls for one: average velocity from a position graph, tangent lines on the same grid as the function, increasing/decreasing, concavity, extrema, slope fields, phase lines or planes)
- Draw the actual figure with readable scales, axis labels with units, the relevant domain endpoints, and open or closed points where needed.
- Never pre-draw what the student is asked to construct (for example, the requested tangent line).
- Use enough plotted points and grid bounds that include all of the curve; never cut off curve data or endpoints.
- A later part may reuse a graph given earlier in the same question.

NUMBERS
Use the calculator to check every number before you write it: givens printed in the statement, table entries, graph coordinates, function and derivative values, tangent points and line endpoints, zeros and the sign on every relevant subinterval, and every answer. Put ALL of your checks in ONE calculator call (one expression per line); make a second call only if a check fails."""

FORMAT_RULES = r"""LATEX FORMAT (inside the tags)
- It is pasted into a LaTeX exam-class document that loads amsmath, amssymb, and pgfplots. Do not use any other package or define new commands.
- Inline math: $...$. Displayed math: \[ ... \]. Never use $$, \( \), or numbered equation environments; for multi-line work use \begin{aligned} inside \[ \].
- Keep inline math short so it never breaks across lines; put any formula longer than about 25 characters in displayed math.
- Use LaTeX commands for every math symbol (\le, \infty, \pi, \to, \cdot, \sqrt{}). Text is plain ASCII<<ACCENTS>>. No Unicode math symbols, no curly quotes.
- Write a literal dollar sign as \$ and a percent sign as \%.
- Do not use \section, \question, \part, \begin{parts}, \newpage, \vspace, markdown, or bullet characters.
- Use 0 to 4 <part> tags. Do not write (a), (b) labels yourself; they are added automatically.
- Tables: \begin{center}\begin{tabular}{|c|c|c|} with \hline rules, header row first\end{tabular}\end{center}.
- Graphs: pgfplots inside \begin{center}...\end{center}, for example
  \begin{tikzpicture}\begin{axis}[width=7cm, height=5cm, axis lines=middle, xlabel={$t$ (s)}, ylabel={$s$ (m)}, xmin=0, xmax=6, ymin=0, ymax=40, grid=both]\addplot[thick, domain=0:6, samples=100]{t^2+2*t};\addplot[only marks, mark=*] coordinates {(0,0) (6,48)};\end{axis}\end{tikzpicture}
  Use mark=o for an open point. Right after every graph add one sentence that begins "Graph description:" and describes it in words for students who cannot see it.
- In <answer>, give only the final results, labeled (a), (b), ... when there are parts. Do not use \boxed.
- In <solution>, show every step with short explanations between steps."""

QUICK_GUIDE = {
    "mc": ("MULTIPLE CHOICE: one stem and exactly 4 <choice> tags. Exactly one choice is correct; the "
           "other three are plausible and each reflects a specific common error or misconception. "
           "Put numerical choices in increasing order. Never use \"all of the above\" or \"none of the above\", "
           "and do not make the correct choice the longest. In <answer> give the letter and the choice, for example C. "
           "Explain in <solution> why each wrong choice is wrong."),
    "blank": ("SENTENCE FRAME AND WORD BANK: the statement is a complete problem to solve (no blanks, no "
              "underscores, no [[blank]] markers; the instruction to write a paragraph is added automatically, "
              "so do not write it). Give 2 to 4 <frame> sentence starters in the order a solution unfolds; each "
              "starter stops at the point where the student's own words or math continue (for example "
              "\"With this substitution, du equals\"), with no blank, line, or ellipsis. Give a word bank of "
              "<word> tags (words, short phrases, or inline math) with the terms and results the paragraph needs "
              "plus 1 or 2 extra that do not belong; the student must still do the calculation to decide which "
              "to use. In <answer> write the model paragraph, with the frame completed and the final result."),
    "match": ("MATCHING: 3 to 5 <left> items and one more <right> option than there are left items, in "
              "shuffled order (the options are lettered A, B, C... and the items numbered automatically). "
              "Keep every item short, with inline math only. Say what is being matched in the statement. "
              "In <answer> write the key as 1-C, 2-A, and so on."),
}

QUICK_BLOCKS = {
    "mc": """<problem id="N">
<title></title>
<statement>question stem</statement>
<choice>first choice</choice>
<choice>second choice</choice>
<choice>third choice</choice>
<choice>fourth choice</choice>
<answer>C: the correct choice</answer>
<solution>worked solution that reaches the answer and says why each other choice is wrong</solution>
</problem>""",
    "blank": """<problem id="N">
<title></title>
<statement>the problem to solve</statement>
<frame>first sentence starter</frame>
<frame>second sentence starter</frame>
<word>word, phrase, or expression</word>
<word>word, phrase, or expression</word>
<answer>model paragraph</answer>
<solution>worked solution</solution>
</problem>""",
    "match": """<problem id="N">
<title></title>
<statement>what to match with what</statement>
<left>item</left>
<left>item</left>
<left>item</left>
<right>option</right>
<right>option</right>
<right>option</right>
<right>option</right>
<answer>1-C, 2-A, 3-D</answer>
<solution>why each pair matches</solution>
</problem>""",
}

BLOCK_FORMAT = """<problem id="1">
<title></title>
<statement>problem stem in LaTeX</statement>
<part>first task</part>
<part>second task</part>
<answer>final answer(s)</answer>
<solution>complete worked solution</solution>
</problem>"""


def _rules(lang):
    acc = " plus Spanish accented letters and inverted punctuation" if lang == "es" else ""
    return QUALITY_RULES + "\n\n" + FORMAT_RULES.replace("<<ACCENTS>>", acc)


def _scope(course, std, catalog):
    codes = [s["code"] for s in catalog]
    i = codes.index(std["code"]) if std["code"] in codes else -1
    later = "; ".join(f"{s['code']} {s['title']}" for s in catalog[i + 1:]) if i >= 0 else ""
    note = SCOPE_NOTES.get(course, {}).get(int(std["code"].split("-")[1]), "")
    text = f"Later standards in this course (not assessment targets here): {later or 'none'}."
    return text + (f" {note}" if note else "")


def _std_context(course, std):
    c = COURSES[course]
    subs = "\n".join(f"  {std['code']}.{i}: {s}" for i, s in enumerate(std["subskills"], 1))
    return (f"Course: {c['code']} {c['name']} (California community college; {c['textbook']}).\n"
            + (f"{c['note']}\n" if c.get("note") else "")
            + f"Learning standard {std['code']} -- {std['title']}"
            + (f" (Sec. {std['sections']})" if std.get("sections") else "") + "\n"
            + f"Description: {std['description']}\nSubskills:\n{subs}")


def build_prompt(course, std, catalog, slots, lang, version, avoid=None, others=None, names=None,
                 new_function_type=False):
    language = ("Write every problem, part, answer, and solution in Spanish (as spoken in a "
                "California community college classroom), with standard math notation."
                if lang == "es" else "Write in English.")
    lines = []
    for s in slots:
        line = f'{s["id"]}. type: {s["type"].upper()}; subskill {s["subskill_code"]} -- {s["subskill"]}'
        if s.get("context"):
            line += f"; context family: {s['context']}"
        if s.get("function") and COURSES[course].get("functions", True):
            line += f"; function family: {s['function']}"
        if s.get("quick"):
            line += f"; format: QUICK-ANSWER {QUICK_NAMES[s['quick']]}"
        if s.get("graph"):
            line += f"; GRAPH: {s['graph'].upper()}"
        if s.get("simple"):
            line += "; format: SIMPLE (short routine parts)"
        if s.get("note"):
            line += f"; the instructor asks for: {s['note']}"
        lines.append(line)
    types_used = sorted({s["type"] for s in slots}, key=QUESTION_TYPES.index)
    quick_used = [f for f in QUICK_FORMATS if any(s.get("quick") == f for s in slots)]
    quick_text = ""
    if quick_used:
        quick_text = ("\nQuick-answer formats (for the slots marked QUICK-ANSWER). These are short, gradable items "
                      "that still test the slot's type and subskill, and students work them out and show their "
                      "work, so they must not be answerable by guessing or by recall alone. Use no <part> tags "
                      "in them; use these blocks instead of the standard block.\n"
                      + "\n".join("- " + QUICK_GUIDE[f] for f in quick_used)
                      + "\n\nBlock formats for quick-answer problems:\n"
                      + "\n\n".join(QUICK_BLOCKS[f] for f in quick_used) + "\n")
    simple_text = ("\n" + SIMPLE_GUIDE + "\n") if any(sl.get("simple") for sl in slots) else ""
    graph_text = ""
    graph_used = [m for m in GRAPH_MODES if any(s.get("graph") == m for s in slots)]
    if graph_used:
        graph_text = ("\nGraph/table slots (marked GRAPH). The problem must revolve around the graph or table named "
                      "by its mode (graphs in pgfplots, with readable scales and axis labels with units; tables in tabular), "
                      "but ONLY when that is realistic for the subskill: the graph or table must be something a "
                      "student would genuinely use for this skill, with plausible data. If there is any doubt, or it would be "
                      "contrived or forced, write a regular problem with no graph or table for that slot. It still tests the slot's type "
                      "and subskill, and it can combine with the slot's other format settings.\n"
                      + "\n".join("- " + GRAPH_GUIDE[m] for m in graph_used) + "\n")
    if is_accumulation(course, std):
        graph_text += ("\nAccumulation standard: the problems NOT marked GRAPH use traditional function notation "
                       "(formulas such as f(x) = 3 - x^2, with integrals and average values computed from the "
                       "formula). Mix both kinds across the handout.\n")
    avoid_text = (f"\nWrite a different problem from this earlier version (new function, numbers, and "
                  f"context):\n{avoid}\n" if avoid else "")
    if new_function_type and avoid and is_geometry(course, std):
        avoid_text += ("Assess the same skill with a DIFFERENT graph, shapes, and numbers; stay within the "
                       "geometry-only rule above.\n")
    elif new_function_type and avoid:
        avoid_text += ("Assess the same skill with a DIFFERENT TYPE of function than the earlier version "
                       "(for example polynomial -> rational, exponential, trigonometric, radical, or "
                       "logarithmic, whichever types this standard and the earlier standards allow).\n")
    if names:
        avoid_text += f"\nNames available for this handout (use only if a person is needed): {', '.join(names)}.\n"
    if others:
        avoid_text += ("\nOther problems on this handout are written separately and cover: "
                       + "; ".join(f"{o['type']} on {o['subskill_code']}" for o in others)
                       + ". Choose functions, numbers, and contexts that a typical version of those "
                         "problems would not use, so the handout doesn't repeat itself.\n")
    return f"""You are an experienced mathematics professor writing problems for {HANDOUT_PURPOSE[kind(version)]}

{_std_context(course, std)}
{_scope(course, std, catalog)}

Question types:
{chr(10).join('- ' + TYPE_GUIDE[t] for t in types_used)}
{quick_text}{simple_text}{graph_text}
Write exactly {len(slots)} problem(s), one per slot, in this order. Each problem must assess its assigned subskill and be of its assigned type. Vary functions, numbers, and contexts so no two problems feel alike.
{chr(10).join(lines)}
{avoid_text}
{language}

First use the calculator to check your numbers. Then return only the problem blocks, in this exact format, using the slot number as the id:
{BLOCK_FORMAT}

{_rules(lang)}"""


# ------------------------------------------------------------------
# Parsing and cleanup
# ------------------------------------------------------------------
BLOCK_RE = re.compile(r'<problem\s+id\s*=\s*"?(\d+)"?\s*>(.*?)</problem>', re.S)
UNICODE_MAP = {
    "\u2018": "`", "\u2019": "'", "\u201c": "``", "\u201d": "''", "\u2014": "---", "\u2013": "--",
    "\u2212": "-", "\u2032": "'", "\u2033": "''", "\u00a0": " ", "\u2026": "...",
    "\u2264": r"\ensuremath{\le}", "\u2265": r"\ensuremath{\ge}", "\u2260": r"\ensuremath{\neq}",
    "\u221e": r"\ensuremath{\infty}", "\u2192": r"\ensuremath{\to}", "\u00d7": r"\ensuremath{\times}",
    "\u00b7": r"\ensuremath{\cdot}", "\u22c5": r"\ensuremath{\cdot}", "\u03c0": r"\ensuremath{\pi}",
    "\u0394": r"\ensuremath{\Delta}", "\u03b8": r"\ensuremath{\theta}", "\u00b1": r"\ensuremath{\pm}",
    "\u2248": r"\ensuremath{\approx}", "\u00b0": r"\ensuremath{^\circ}", "\u221a": r"\ensuremath{\surd}",
    "\u222b": r"\ensuremath{\int}", "\u00b2": r"\ensuremath{^2}", "\u00b3": r"\ensuremath{^3}",
    "\u2211": r"\ensuremath{\sum}", "\u03bb": r"\ensuremath{\lambda}", "\u03c9": r"\ensuremath{\omega}",
}
FORBIDDEN_RE = re.compile(r"\\(newpage|clearpage|pagebreak|vspace\*?\s*\{[^}]*\}|section\*?\s*\{[^}]*\})")


def _tag(body, name):
    m = re.search(rf"<{name}>(.*?)</{name}>", body, re.S)
    return m.group(1).strip() if m else ""


def clean_latex(text):
    """Normalize harmless syntax so valid math typesets; never rewrites the mathematics."""
    warnings = []
    if not text:
        return text, warnings
    for u, r in UNICODE_MAP.items():
        text = text.replace(u, r)
    text = re.sub(r"\$\$(.+?)\$\$", r"\\[\1\\]", text, flags=re.S)
    text = re.sub(r"\\\((.+?)\\\)", r"$\1$", text, flags=re.S)
    text = FORBIDDEN_RE.sub("", text)
    for bad in (r"\question", r"\begin{parts}", r"\end{parts}", r"\begin{questions}", r"\end{questions}"):
        if bad in text:
            warnings.append(f"removed {bad}")
            text = text.replace(bad, "")
    text = re.sub(r"\\part\b(?!ial)", "", text)
    odd = sorted({c for c in text if ord(c) > 255})
    if odd:
        warnings.append("replaced unsupported characters: " + " ".join(odd))
        text = "".join("?" if ord(c) > 255 else c for c in text)
    if len(re.findall(r"(?<!\\)\$", text)) % 2:
        warnings.append("unbalanced $ signs")
    if text.count("{") - text.count(r"\{") != text.count("}") - text.count(r"\}"):
        warnings.append("unbalanced braces")
    return text, warnings


def quick_issues(p):
    """Structural problems in a quick-answer problem (these show as warnings)."""
    q, out = p.get("quick"), []
    if q == "mc":
        if len(p.get("choices", [])) < 3:
            out.append("multiple choice needs at least 3 choices")
        if not re.match(r"\s*\(?[A-Ha-h]\b", p.get("answer", "")):
            out.append("multiple-choice answer should start with the letter of the correct choice")
    elif q == "blank":
        if len(p.get("frame", [])) < 2:
            out.append("sentence frame needs at least 2 sentence starters")
        if len(p.get("bank", [])) < 3:
            out.append("word bank needs at least 3 entries")
        if "[[blank]]" in p["statement"] or any("[[blank]]" in f for f in p.get("frame", [])):
            out.append("remove [[blank]] markers: students write a paragraph, not fill in blanks")
    elif q == "match":
        if len(p.get("left", [])) < 2:
            out.append("matching needs at least 2 items")
        if len(p.get("right", [])) < len(p.get("left", [])):
            out.append("matching needs at least as many options as items")
    return out


def parse_problems(text, slots):
    found = {int(i): body for i, body in BLOCK_RE.findall(text)}
    problems, missing = [], []
    for s in slots:
        body = found.get(s["id"])
        if body is None:
            missing.append(s)
            continue
        p = dict(s)
        p["warnings"] = []
        for field in ("title", "statement", "answer", "solution"):
            p[field], w = clean_latex(_tag(body, field))
            p["warnings"] += w
        if not p["title"]:  # tolerate an unclosed <title>; an empty title means "no label"
            m = re.search(r"<title>([^<\n]*)\n", body)
            p["title"] = m.group(1).strip() if m else ""
        p["title"] = re.sub(r"[$\\{}]", "", p["title"])[:60]
        p["parts"] = []
        for part in re.findall(r"<part>(.*?)</part>", body, re.S):
            part = re.sub(r"^\s*\(?[a-dA-D]\)\s*", "", part.strip())
            cleaned, w = clean_latex(part)
            p["parts"].append(cleaned)
            p["warnings"] += w
        if p.get("quick"):
            p["parts"] = []
            for field, tag in (("choices", "choice"), ("frame", "frame"), ("bank", "word"), ("left", "left"), ("right", "right")):
                items = []
                for raw in re.findall(rf"<{tag}>(.*?)</{tag}>", body, re.S):
                    cleaned, w = clean_latex(raw.strip())
                    items.append(cleaned)
                    p["warnings"] += w
                p[field] = items
            p["warnings"] += quick_issues(p)
        if not p["statement"]:
            p["warnings"].append("empty statement")
        problems.append(p)
    return problems, missing


def block_text(p, pid=None):
    parts = "".join(f"<part>{x}</part>\n" for x in p.get("parts", []))
    for field, tag in (("choices", "choice"), ("frame", "frame"), ("bank", "word"), ("left", "left"), ("right", "right")):
        parts += "".join(f"<{tag}>{x}</{tag}>\n" for x in p.get(field, []))
    return (f'<problem id="{pid or p["id"]}">\n<title>{p.get("title", "")}</title>\n'
            f'<statement>{p["statement"]}</statement>\n{parts}<answer>{p.get("answer", "")}</answer>\n'
            f'<solution>{p.get("solution", "")}</solution>\n</problem>')


def generate_summative(client, course, picks, catalog, lang, title, on_event=None, cancel=None,
                       on_tick=None, workers=3):
    """One assessment over several standards. picks = [(std_code, {type: count}), ...] in print order.
    Each standard is written, reviewed, and typeset like a Quest (in parallel), then merged.
    on_event(label, stage) and on_tick() are called from THIS thread. Returns the merged handout dict."""
    cancel = cancel or threading.Event()
    guarded = _GuardedClient(client, cancel)
    by_code = {s["code"]: s for s in catalog}
    q = queue.Queue()

    # 20-40% of ALL the problems are graph-based; spread over the standards in proportion to their size
    sizes = [sum(int(cn.get(t, 0)) for t in QUESTION_TYPES) for _, cn in picks]
    total = sum(sizes)
    lo, hi = math.ceil(total * GRAPH_SHARE[0] - 1e-9), int(total * GRAPH_SHARE[1] + 1e-9)
    want = random.randint(lo, hi) if lo <= hi else min(1, total)
    shares = [want * s / total if total else 0 for s in sizes]
    gk = [min(int(x), s) for x, s in zip(shares, sizes)]
    for i in sorted(range(len(sizes)), key=lambda i: shares[i] - gk[i], reverse=True):
        if sum(gk) >= want:
            break
        if gk[i] < sizes[i]:
            gk[i] += 1
    graph_k = {code: g for (code, _), g in zip(picks, gk)}

    def work(code, counts):
        def report(stage):
            if cancel.is_set():
                raise Cancelled()
            q.put((code, stage))
        return generate_version(guarded, course, by_code[code], catalog, "quest1", counts, lang, report,
                                graph_k=graph_k[code])

    pool = ThreadPoolExecutor(max_workers=workers)
    futs = {pool.submit(work, code, counts): code for code, counts in picks}
    pending, results = set(futs), {}
    try:
        while pending:
            time.sleep(0.4)
            if on_tick:
                on_tick()
            if cancel.is_set():
                raise Cancelled()
            while not q.empty():
                code, stage = q.get()
                if on_event:
                    on_event(code, stage)
            for f in [f for f in pending if f.done()]:
                pending.discard(f)
                results[futs[f]] = f.result()   # raises if that standard failed
                if on_event:
                    on_event(futs[f], "Done")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    codes = [code for code, _ in picks]
    problems, notes, review, timings = [], [], {"checked": 0, "fixed": 0, "unresolved": 0}, {}
    for code in codes:
        r = results[code]
        for p in r["problems"]:
            p = dict(p)
            p["std_code"] = code
            problems.append(p)
        notes += [f"{code}: {n}" for n in r.get("notes", [])]
        for k in review:
            review[k] += r.get("review", {}).get(k, 0)
        for k, v in r.get("timings", {}).items():
            timings[k] = max(timings.get(k, 0), v)
    for i, p in enumerate(problems, 1):
        p["id"] = i
    std = {"code": "SUM", "title": title.strip() or LABELS[lang][SUMMATIVE], "sections": "", "description": "",
           "subskills": [], "codes": codes, "titles": {c: by_code[c]["title"] for c in codes}}
    return {"course": course, "std": std, "version": SUMMATIVE, "lang": lang, "problems": problems,
            "notes": notes, "review": review, "timings": timings}


def _slot(p, pid=1):
    s = {k: p[k] for k in ("type", "subskill_code", "subskill") if k in p}
    if p.get("context"):
        s["context"] = p["context"]
    if p.get("quick"):
        s["quick"] = p["quick"]
    if p.get("simple"):
        s["simple"] = True
    s["id"] = pid
    return s


# ------------------------------------------------------------------
# Independent review and repair
# ------------------------------------------------------------------
FINDING_RE = re.compile(r'<finding\s+problem\s*=\s*"?(\d+)"?\s+verdict\s*=\s*"?([a-z_]+)"?\s*>(.*?)</finding>', re.S)


def build_review_prompt(course, std, catalog, problems):
    blocks = "\n\n".join(
        f"[Problem {p['id']}: {p['type']}{', quick-answer ' + QUICK_NAMES[p['quick']] if p.get('quick') else ''}, "
        f"subskill {p['subskill_code']} -- {p['subskill']}]\n{block_text(p)}"
        for p in problems)
    return f"""You are an independent reviewer checking problems before they go to students. You did not write them.

{_std_context(course, std)}
{_scope(course, std, catalog)}

For EVERY problem, check:
1. Every number: givens printed in the statement, table entries, graph coordinates, function and derivative values, tangent points, zeros and the sign on each relevant subinterval, every step of the solution, and the final answer. Recompute them with the calculator.
2. The answer and solution are correct and complete, and each part can be answered from the information given.
3. Scope: it assesses this standard and its assigned subskill and type, and does not require a later standard's method.
4. Realism: sensible units and domain, plausible magnitudes and signs, nonnegative levels stay nonnegative, levels vs. rates and revenue vs. profit are distinguished, any jump has a credible mechanism, consistent time units.
5. Wording: tasks agree with the results (for example, no "explain the negative sign" when the value is zero), no contradictions, no repeated formulas or giveaways.
6. Common sense: estimate the everyday ballpark of every money amount and quantity yourself and compare. A value far outside what a person would expect (for example, thousands of dollars of marginal revenue for one concert ticket) is a confirmed_error, even if the algebra is right.
7. Culturally relevant and affirming (Hartnell College Equity-Minded Rubric): the context connects to community college students' lives and is framed with assets and agency; people and names are not stereotyped or homogeneous; no deficit framing, stereotype-threat language, shaming of mistakes, or upsetting or wealth-assuming topics. Report violations as confirmed_error, saying what to change.
8. Interpretation: the result is believable enough that a student can trust their own computation (value, sign, units, and every distractor, word, or option are realistic in the context). If the problem asks for the units or meaning of a derivative or other rate, the statement has one bold \\textbf{{...}} sentence naming the input and output quantities with their units; report a missing or wrong one as confirmed_error.
9. Quick-answer problems: exactly one choice is correct (multiple choice), each word-bank entry the paragraph needs is correct, the extra entries clearly do not belong, and the model paragraph solves the problem using the frame (sentence frame and word bank), and every item has exactly one correct option (matching). The answer matches the key. Distractors are plausible but definitely wrong. Students must work to decide; it cannot be answered by guessing or recall alone.

Put all of your recomputations in ONE calculator call (one expression per line); make a second call only to confirm a suspected error. Before you call something an error, verify it with the calculator. A proposed root must be checked by substitution, and signs tested on both sides. A task can legitimately have several sign intervals. If your check shows the work is correct, report verified_correct, not an error.

Return only findings, at least one per problem, in this format:
<finding problem="N" verdict="confirmed_error">what is wrong, exactly where, and the corrected value or fix</finding>
<finding problem="N" verdict="verified_correct">what you checked</finding>
<finding problem="N" verdict="nonblocking_note">optional minor suggestion</finding>

Problems:
{blocks}"""


def parse_findings(text):
    out = {}
    for pid, verdict, body in FINDING_RE.findall(text):
        out.setdefault(int(pid), []).append({"verdict": verdict, "text": " ".join(body.split())})
    return out


def build_repair_prompt(course, std, catalog, problems, findings, lang, version):
    items = []
    for p in problems:
        errs = "\n".join(f"- {f['text']}" for f in findings.get(p["id"], []) if f["verdict"] == "confirmed_error")
        items.append(f"Confirmed errors for problem {p['id']} ({p['type']}{', quick-answer ' + QUICK_NAMES[p['quick']] if p.get('quick') else ''}, subskill {p['subskill_code']}"
                     f"{', context family: ' + p['context'] if p.get('context') else ''}):\n{errs}\n\n{block_text(p)}")
    return f"""An independent review found confirmed errors in these problems for {HANDOUT_PURPOSE[kind(version)]}

{_std_context(course, std)}
{_scope(course, std, catalog)}

Rewrite each problem below so every confirmed error is fixed:
- Correct a wrong number everywhere it appears: statement, tables, graphs, answer, and solution.
- Update any wording that depends on a changed result (a sign, a zero, a maximum).
- If an application model is unrealistic, replace the whole application, including all of its parts, graphs, and answers. Never keep an unrealistic model only because its algebra works.
- Keep the same type and subskill. Keep everything that was already correct.
- Keep a quick-answer problem in its same format (multiple choice, sentence frame and word bank, or matching) with the same tags; fix choices, words, items, and the key together.
- Use the calculator to check every number.
{"Write in Spanish." if lang == "es" else "Write in English."}

Return only the corrected problem blocks, with the same ids, in the same format.

{chr(10).join(items)}

{_rules(lang)}"""


def review_and_repair(client, course, std, catalog, problems, lang, version, report=lambda s: None):
    """Independent review, then targeted repair of confirmed errors (bounded).
    Returns (problems, summary dict)."""
    summary = {"checked": len(problems), "fixed": 0, "unresolved": 0, "notes": []}
    to_review = list(problems)
    for rnd in range(MAX_REVIEW_ROUNDS):
        report("Checking the math" if rnd == 0 else "Re-checking the fixes")
        findings = {}
        for text, _ in _parallel(lambda g: call_claude(client, build_review_prompt(course, std, catalog, g)),
                                 _type_groups(to_review)):
            findings.update(parse_findings(text))
        bad = [p for p in to_review
               if any(f["verdict"] == "confirmed_error" for f in findings.get(p["id"], []))]
        for p in to_review:
            p["review"] = findings.get(p["id"], [])
        if not bad:
            return problems, summary
        if rnd == MAX_REVIEW_ROUNDS - 1:
            break
        report(f"Fixing {len(bad)} problem(s)")

        def repair(group):
            text, _ = call_claude(client, build_repair_prompt(course, std, catalog, group, findings, lang, version))
            return parse_problems(text, [_slot(p, p["id"]) for p in group])[0]
        by_id = {f["id"]: f for got in _parallel(repair, _type_groups(bad)) for f in got}
        for p in bad:
            if p["id"] in by_id:
                new = by_id[p["id"]]
                new["repaired_from"] = [f["text"] for f in findings[p["id"]] if f["verdict"] == "confirmed_error"]
                problems[problems.index(p)] = new
                summary["fixed"] += 1
        to_review = [problems[i] for i, p in enumerate(problems) if p.get("repaired_from") and p["id"] in by_id]
    for p in problems:
        errs = [f["text"] for f in p.get("review", []) if f["verdict"] == "confirmed_error"]
        if errs:
            summary["unresolved"] += 1
            p.setdefault("warnings", []).append("Review still reports: " + errs[0][:300])
    return problems, summary


# ------------------------------------------------------------------
# Generation
# ------------------------------------------------------------------
def _parallel(fn, items, workers=3):
    """Run fn over items in threads (Claude calls are network-bound)."""
    if len(items) <= 1:
        return [fn(x) for x in items]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fn, items))


def _type_groups(items):
    return [g for g in ([x for x in items if x["type"] == t] for t in QUESTION_TYPES) if g]
def generate_version(client, course, std, catalog, version, counts, lang, report=lambda s: None, rng=random,
                     graph_k=None):
    """Write, review, repair, and compile-check one handout version."""
    slots = plan_problems(std, counts, rng, graph_k=graph_k, course=course)
    groups = _type_groups(slots)
    all_names = pick_names(rng, k=max(4, 3 * len(slots)))
    group_names, pos = {}, 0
    for gi, g in enumerate(groups):  # disjoint name lists, so no name repeats across the handout
        take = max(2, 3 * len(g))
        group_names[gi] = all_names[pos:pos + take]
        pos += take
    notes, timings = [], {}
    t0 = time.time()
    report("Writing problems")

    def write(item):
        gi, group = item
        names = group_names[gi]
        others = [s for s in slots if s not in group]
        text, _ = call_claude(client, build_prompt(course, std, catalog, group, lang, version, others=others,
                                                   names=names))
        got, missing = parse_problems(text, group)
        if missing:  # one more try for anything that didn't come back
            text2, _ = call_claude(client, build_prompt(course, std, catalog, missing, lang, version,
                                                        others=others, names=names))
            extra, missing = parse_problems(text2, missing)
            got += extra
        return got, missing

    problems, still = [], []
    for got, missing in _parallel(write, list(enumerate(groups))):
        problems += got
        still += missing
    problems.sort(key=lambda p: p["id"])
    if still:
        notes.append(f"{len(still)} problem(s) could not be written; generate again or lower the count.")
    timings["writing"] = time.time() - t0
    if not problems:
        raise RuntimeError("Claude returned no problems. Nothing was saved; please try again.")
    t1 = time.time()
    problems, summary = review_and_repair(client, course, std, catalog, problems, lang, version, report)
    timings["review"] = time.time() - t1
    if find_pdflatex():
        t2 = time.time()
        report("Typesetting")
        problems = repair_latex(client, course, std, catalog, problems, lang, version, notes)
        timings["typesetting"] = time.time() - t2
    return {"course": course, "std": std, "version": version, "lang": lang,
            "problems": problems, "notes": notes, "review": summary, "timings": timings}


def _write_one(client, course, std, catalog, slot, lang, version, avoid, new_function_type=False,
               others=None, used_names=()):
    text, _ = call_claude(client, build_prompt(course, std, catalog, [slot], lang, version, avoid=avoid,
                                               names=pick_names(k=4, exclude=used_names), new_function_type=new_function_type,
                                               others=others),
                          max_tokens=8000)
    new, _ = parse_problems(text, [slot])
    if not new:
        raise RuntimeError("Claude did not return a problem. Try again.")
    new[0]["id"] = 1
    p = review_and_repair(client, course, std, catalog, new, lang, version)[0][0]
    if find_pdflatex():
        p = repair_latex(client, course, std, catalog, [p], lang, version, [])[0]
    return p


def regenerate_problem(client, course, std, catalog, problem, lang, version, existing=()):
    """Replace one problem: same type and subskill, new function, numbers, and context."""
    p = _write_one(client, course, std, catalog, _slot(problem, 1), lang, version, problem["statement"],
                   used_names=names_in_use(existing))
    p["id"] = problem["id"]
    return p


def duplicate_problem(client, course, std, catalog, problem, lang, version, new_id, existing=()):
    """One MORE problem on the same skill and type, using a different type of function."""
    slot = _slot(problem, 1)
    if slot.get("context"):  # and a different kind of real-world setting
        others = [c for c in CONTEXT_FAMILIES if c != slot["context"]]
        slot["context"] = random.choice(others)
    p = _write_one(client, course, std, catalog, slot, lang, version, problem["statement"],
                   new_function_type=True, used_names=names_in_use(list(existing) + [problem]))
    p["id"] = new_id
    return p


def _new_slot(std, qtype, subskill_index=None, course=None):
    i = subskill_index if subskill_index is not None else random.randrange(len(std["subskills"]))
    slot = {"type": qtype, "subskill_code": f"{std['code']}.{i + 1}", "subskill": std["subskills"][i], "id": 1,
            "function": random.choice(GEOMETRY_FAMILIES if is_geometry(course, std) else FUNCTION_FAMILIES)}
    if qtype == "interpretation":
        slot["context"] = random.choice(CONTEXT_FAMILIES)
    if random.random() < 0.3:   # about 30% use a graph or table, as in new handouts
        slot["graph"] = random.choice([m for m in GRAPH_MODES if m != "accumulate"])
    return slot


def add_problem(client, course, std, catalog, existing, qtype, lang, version, new_id,
                subskill_index=None, note=""):
    """Claude writes one more problem of the chosen type (and subskill, if given), following an
    optional note from the instructor, unlike the problems already on the handout."""
    slot = _new_slot(std, qtype, subskill_index, course)
    if note.strip():
        slot["note"] = note.strip()[:500]
    p = _write_one(client, course, std, catalog, slot, lang, version, None,
                   others=[_slot(q) for q in existing], used_names=names_in_use(existing))
    p.pop("note", None)
    p["id"] = new_id
    p["added"] = "claude"
    return p


def build_own_prompt(course, std, catalog, typed, qtype, lang, version, subskill_index=None):
    language = ("The handout is in Spanish: keep the instructor's Spanish wording, and write the answer and "
                "solution in Spanish." if lang == "es" else "Write the answer and solution in English.")
    sub = (f"It assesses subskill {std['code']}.{subskill_index + 1}." if subskill_index is not None else
           "Decide which subskill it assesses best and give its number in a <subskill> tag, for example "
           "<subskill>2</subskill> for " + f"{std['code']}.2.")
    return f"""An instructor typed their own problem for {HANDOUT_PURPOSE[kind(version)]}

{_std_context(course, std)}

The problem is a {qtype.upper()} problem. {sub}

The instructor typed:
<typed>
{typed.strip()}
</typed>

Your job is to typeset it, not to rewrite it:
- Keep the instructor's question, numbers, functions, context, and wording. Fix only obvious typos and notation.
- Put all mathematics in LaTeX (inline $...$; displayed \\[ ... \\] only for a long expression on its own line).
  Plain-text math such as x^2, sqrt(x), 3/4, f'(x), or e^(2x) becomes $x^2$, $\\sqrt{{x}}$, $\\frac{{3}}{{4}}$, $f'(x)$, $e^{{2x}}$.
- If it has several tasks (a), (b), ..., put each one in its own <part> without the letter.
- Write the correct final answer and a complete worked solution. Use the calculator to check every number.
- If the problem as typed has a mistake or cannot be answered, still typeset it exactly, and explain the issue
  in one sentence inside <issue>...</issue> after the problem block.
{language}

Return the block in this exact format, with id="1":
{BLOCK_FORMAT}

{FORMAT_RULES.replace('<<ACCENTS>>', ' plus Spanish accented letters and inverted punctuation' if lang == 'es' else '')}"""


def format_own_problem(client, course, std, catalog, typed, qtype, lang, version, new_id, subskill_index=None):
    """The instructor's own problem, typeset in LaTeX with an answer and worked solution.
    The math is checked but never changed: any problem found is reported, not 'fixed'."""
    if not typed.strip():
        raise ValueError("Type the problem first.")
    text, _ = call_claude(client, build_own_prompt(course, std, catalog, typed, qtype, lang, version,
                                                   subskill_index), max_tokens=8000)
    if subskill_index is None:
        m = re.search(r"<subskill>\s*(\d+)\s*</subskill>", text)
        k = int(m.group(1)) - 1 if m else 0
        subskill_index = k if 0 <= k < len(std["subskills"]) else 0
    slot = {"type": qtype, "subskill_code": f"{std['code']}.{subskill_index + 1}",
            "subskill": std["subskills"][subskill_index], "id": 1}
    new, _ = parse_problems(text, [slot])
    if not new:
        raise RuntimeError("Claude could not format that problem. Try again, or simplify the wording.")
    p = new[0]
    issue = re.search(r"<issue>(.*?)</issue>", text, re.S)
    if issue and issue.group(1).strip():
        p["warnings"].append("Check this problem: " + issue.group(1).strip()[:400])
    # independent check of the answer key (reported only; the instructor's wording stays)
    findings = parse_findings(call_claude(client, build_review_prompt(course, std, catalog, [p]))[0])
    p["review"] = findings.get(1, [])
    for f in p["review"]:
        if f["verdict"] == "confirmed_error":
            p["warnings"].append("Review note: " + f["text"][:400])
    if find_pdflatex():
        p = repair_latex(client, course, std, catalog, [p], lang, version, [])[0]
    p["id"] = new_id
    p["added"] = "instructor"
    return p


def insert_position(problems, qtype):
    """New problems go at the end of their own type group (skill, then conceptual, then interpretation)."""
    order = QUESTION_TYPES.index(qtype)
    last = -1
    for i, q in enumerate(problems):
        if QUESTION_TYPES.index(q["type"]) <= order:
            last = i
    return last + 1


def problems_compile(problems, course="calc1", lang="en"):
    std = {"code": "S-0", "title": "check", "sections": "", "description": "", "subskills": []}
    h = {"course": course, "std": std, "version": "preparation", "lang": lang,
         "problems": [dict(p) for p in problems]}
    return _pdflatex(build_tex(h), runs=1, timeout=120)[0] is not None


def repair_latex(client, course, std, catalog, problems, lang, version, notes, attempts=2):
    if problems_compile(problems, course, lang):  # usual case: one compile, done
        return problems
    for p in problems:
        for _ in range(attempts):
            ok, err = problem_compiles(p, course, lang)
            if ok:
                break
            prompt = ("This problem block does not compile in LaTeX (exam class with amsmath, amssymb, "
                      f"pgfplots). pdflatex error:\n{err}\n\nRewrite the block so it compiles. Keep the same "
                      "mathematics, type, and subskill. Return only the corrected block with id=\"1\".\n\n"
                      f"{block_text(p, 1)}\n\n{FORMAT_RULES.replace('<<ACCENTS>>', '')}")
            text, _ = call_claude(client, prompt, max_tokens=8000, calculator=False)
            fixed, _ = parse_problems(text, [_slot(p, 1)])
            if fixed:
                keep = {k: p[k] for k in ("id", "review", "repaired_from") if k in p}
                p.clear()
                p.update(fixed[0])
                p.update(keep)
        else:
            ok, err = problem_compiles(p, course, lang)
            if not ok:
                notes.append(f"Problem {p['id']} still has a LaTeX error; edit or regenerate it.")
                p.setdefault("warnings", []).append("LaTeX error: " + err[:300])
    return problems


class Cancelled(Exception):
    """The instructor cancelled the request."""


class _GuardedClient:
    """Wraps the Anthropic client so no new Claude call starts after Cancel."""

    def __init__(self, client, cancel):
        self._client, self._cancel = client, cancel
        self.messages = self

    def create(self, **kwargs):
        if self._cancel.is_set():
            raise Cancelled()
        return self._client.messages.create(**kwargs)

    def with_options(self, **kwargs):
        inner = self._client.with_options(**kwargs) if hasattr(self._client, "with_options") else self._client
        return _GuardedClient(inner, self._cancel)


def generate_batch(client, course, std, catalog, versions, counts_by_version, lang, on_event=None,
                   workers=3, cancel=None, on_tick=None):
    """Generate several versions of one standard in parallel.
    on_event(version, stage) and on_tick() are called from THIS thread (safe for Streamlit);
    on_tick runs about twice a second so the screen can update and Streamlit can stop
    the run when the instructor clicks Cancel. If this thread is interrupted, or `cancel`
    is set, no new Claude call starts and the call returns without waiting for workers.
    Returns {version: result, Exception, or Cancelled}."""
    cancel = cancel or threading.Event()
    guarded = _GuardedClient(client, cancel)
    q = queue.Queue()
    results = {}

    def reporter(v):
        def report(stage):
            if cancel.is_set():
                raise Cancelled()
            q.put((v, stage))
        return report

    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        futs = {pool.submit(generate_version, guarded, course, std, catalog, v, counts_by_version[v], lang,
                            reporter(v)): v for v in versions}
        pending = set(futs)
        while pending:
            time.sleep(0.4)
            if on_tick:
                on_tick()
            if cancel.is_set():
                for f in pending:
                    results[futs[f]] = Cancelled()
                break
            while not q.empty():
                v, stage = q.get()
                if on_event:
                    on_event(v, stage)
            for f in [f for f in pending if f.done()]:
                pending.discard(f)
                v = futs[f]
                try:
                    results[v] = f.result()
                    if on_event:
                        on_event(v, "Done")
                except Exception as exc:  # noqa: BLE001 -- shown to the instructor
                    results[v] = exc
                    if on_event:
                        on_event(v, "Cancelled" if isinstance(exc, Cancelled) else f"Failed: {exc}")
    except BaseException:
        cancel.set()  # e.g. Streamlit stopped this run because Cancel was clicked
        raise
    finally:
        # never block the screen on work that is no longer wanted
        pool.shutdown(wait=not cancel.is_set(), cancel_futures=True)
    return results


# ------------------------------------------------------------------
# LaTeX assembly
# ------------------------------------------------------------------
def esc(s):
    rep = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
           "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    s = "".join(rep.get(c, c) for c in str(s))
    for u, r in UNICODE_MAP.items():
        s = s.replace(u, r)
    return "".join("?" if ord(c) > 255 else c for c in s)


PREAMBLE = r"""\documentclass[12pt]{exam}
\usepackage[utf8]{inputenc}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage{amsmath,amssymb}
\usepackage[margin=0.9in,headheight=16pt,headsep=14pt,footskip=28pt]{geometry}
\usepackage{pgfplots}
\pgfplotsset{compat=1.16}
\usepackage{needspace}
\usepackage[hidelinks,pdftitle={<<PDFTITLE>>},pdfauthor={<<COURSE>>},pdfsubject={<<PDFTITLE>>},pdflang={<<PDFLANG>>}]{hyperref}
\input{glyphtounicode}
\pdfgentounicode=1
\pagestyle{headandfoot}
\firstpageheader{}{}{}
\runningheader{\small <<STD>> $\cdot$ \textbf{<<VERSION>>}}{}{\small <<PAGE>> \thepage}
\runningheadrule
\firstpagefooter{}{}{}
\runningfooter{}{}{}
\renewcommand{\questionlabel}{\textbf{\thequestion.}}
\renewcommand{\partlabel}{(\thepartno)}
\renewcommand{\choicelabel}{(\thechoice)}
\renewcommand{\arraystretch}{1.3}
\setlength{\parindent}{0pt}
\newcommand{\typetag}[1]{{\setlength{\fboxsep}{1.5pt}\fbox{\footnotesize\sffamily\bfseries #1}}\hspace{0.45em}}
"""


def _space(inches):
    return f"{max(inches, 0):.3f}in"


def _quick_tex(p, L):
    """LaTeX for the answer area of a quick-answer problem (after its statement)."""
    q = p.get("quick")
    if q == "mc" and p.get("choices"):
        env = "oneparchoices" if sum(len(c) for c in p["choices"]) <= 64 else "choices"
        rows = "\n".join(rf"\choice {c}" for c in p["choices"])
        return r"\par\smallskip" + "\n" + rf"\begin{{{env}}}" + "\n" + rows + "\n" + rf"\end{{{env}}}"
    if q == "blank" and p.get("bank"):
        words = r" \qquad ".join(p["bank"])
        frame = r"\par\smallskip ".join(p.get("frame", []))
        box = r"\fbox{\parbox{\dimexpr\linewidth-2\fboxsep-2\fboxrule\relax}{"
        out = rf"\par\smallskip\noindent {L['frame_dir']}"
        if frame:
            out += rf"\par\smallskip\noindent{box}\textbf{{{L['frame']}:}}\par\smallskip {frame}}}}}"
        return out + rf"\par\smallskip\noindent{box}\textbf{{{L['bank']}:}} \quad {words}}}}}"
    if q == "match" and p.get("left"):
        left, right = p["left"], p.get("right", [])
        rows = []
        for i in range(max(len(left), len(right))):
            a = rf"\underline{{\hspace{{0.3in}}}}\,{i + 1}." if i < len(left) else ""
            b = left[i] if i < len(left) else ""
            c = rf"({chr(65 + i)})" if i < len(right) else ""
            d = right[i] if i < len(right) else ""
            rows.append(rf"{a} & {b} & {c} & {d} \\")
        return (r"\par\smallskip\noindent\begin{tabular}{@{}l@{\hspace{0.4em}}p{0.36\linewidth}"
                r"@{\hspace{1.5em}}l@{\hspace{0.4em}}p{0.36\linewidth}@{}}" + "\n" + "\n".join(rows)
                + "\n" + r"\end{tabular}")
    return ""


def _question(p, q_space, part_space, tag="", L=None):
    label = ""  # no bracketed label: the direction is part of the statement
    tagtex = rf"\typetag{{{tag}}}" if tag else ""
    statement = p["statement"]
    out = [r"\par\begin{samepage}", rf"\question {tagtex}{label}{statement}"]
    if p.get("quick"):
        out.append(_quick_tex(p, L or LABELS["en"]))
        if q_space > 0:
            out.append(rf"\par\vspace*{{{_space((1.6 if p['quick'] == 'blank' else 0.6) * q_space)}}}")
    elif p.get("parts"):
        out.append(r"\begin{parts}")
        for part in p["parts"]:
            out.append(rf"\part {part}")
            if part_space > 0:
                out.append(rf"\par\vspace*{{{_space(part_space)}}}")
        out.append(r"\end{parts}")
    elif q_space > 0:
        out.append(rf"\par\vspace*{{{_space(q_space)}}}")
    out.append(r"\par\end{samepage}\penalty-100")
    return "\n".join(out)


def build_tex(h, space_scale=1.0, include_key=True):
    """h: result of generate_version (+ optional 'instructions'). Returns LaTeX source."""
    course, std, version, lang = h["course"], h["std"], h["version"], h["lang"]
    L, C = LABELS[lang], COURSES[course]
    vlabel = L[version]
    code = esc(std["code"])
    summ = version == SUMMATIVE
    ccode = esc(C["code"])   # the class name starts every handout title (MAT 3A, MAT 5, ...)
    shown_title = f"{ccode} --- {esc(std['title'])}" if summ else f"{ccode} {code} --- {esc(std['title'])}"
    pre = (PREAMBLE.replace("<<PDFTITLE>>", esc(f"{C['code']} {std['code']} {vlabel}"))
           .replace("<<COURSE>>", esc(f"{C['code']} {C['name']}"))
           .replace("<<PDFLANG>>", "es-MX" if lang == "es" else "en-US")
           .replace("<<STD>>", esc(f"{C['code']} -- {std['title']}" if summ else f"{C['code']} {std['code']} -- {std['title']}"))
           .replace("<<VERSION>>", esc(vlabel)).replace("<<CODE>>", esc(std["title"]) if summ else code)
           .replace("<<PAGE>>", L["page"]).replace("<<OF>>", L["of"]))
    body = [pre, r"\begin{document}",
            r"\binoppenalty=10000 \relpenalty=10000 \tolerance=1000 \emergencystretch=4em"]
    # Page 1: one bordered box holds the standard title (handout type at the right), its description
    # with the textbook section at the end, and for Quests the MET / NOT MET YET row. Name line follows.
    secs = f"{C['textbook']}, {L['sec']} {std['sections']}" if std.get("sections") and not summ else ""
    body.append(r"\newsavebox\stdtitlebox\newsavebox\stdsecbox\newif\ifsecontitle"
                rf"\sbox\stdtitlebox{{\fontsize{{14}}{{17}}\selectfont\textbf{{{shown_title}}}}}"
                rf"\sbox\stdsecbox{{\sffamily\bfseries {esc(vlabel)}}}")
    inner = (r"\ifdim\dimexpr\wd\stdtitlebox+\wd\stdsecbox+1.5em\relax<\linewidth\secontitletrue\else\secontitlefalse\fi"
             r"\noindent\ifsecontitle\usebox\stdtitlebox\hfill\usebox\stdsecbox"
             r"\else\hfill\usebox\stdsecbox\par\vspace{2pt}\noindent{\raggedright\fontsize{14}{17}\selectfont"
             rf"\bfseries {shown_title}\par}}\fi\par")
    sec_at_end = (r"{\unskip\nobreak\hfil\penalty50\hskip1.5em\hbox{}\nobreak\hfil"
                  rf"\hbox{{\small\itshape {esc(secs)}}}\parfillskip=0pt\par}}") if secs else r"\par"
    if std.get("description"):
        inner += rf"\vspace{{3pt}}\noindent {esc(std['description'])}" + sec_at_end
    if version in QUESTS:  # MET / NOT MET YET are circled by hand
        inner += (r"\vspace{5pt}\hrule\vspace{5pt}\noindent{\small"
                  rf"\mbox{{\textbf{{{esc(L['pass'])}}}}}\hspace{{2.5em}}\mbox{{\textbf{{{esc(L['retake'])}}}}}")
        if version in ("quest2", "quest3"):
            inner += (rf"\hfill\mbox{{{esc(L['attempt'])}: \underline{{\hspace{{0.4in}}}}}}\hfill"
                      rf"\mbox{{{esc(L['ticket_done'])}: $\square$ {esc(L['yes'])}\enspace "
                      rf"$\square$ {esc(L['no'])}}}")
        inner += r"\par}"
    body.append(r"\noindent{\setlength{\fboxsep}{6pt}\fbox{\parbox{\dimexpr\textwidth-2\fboxsep-2\fboxrule}{"
                + inner + r"}}}\par\vspace{10pt}")
    body.append(rf"\noindent {L['name']}: \underline{{\hspace{{2.4in}}}} \hfill {L['date']}: "
                rf"\underline{{\hspace{{1.0in}}}} \hfill {L['section']}: "
                r"\underline{\hspace{0.7in}}" + "\n\\par")
    body.append(r"\par\vspace{10pt}")  # small gap after the standard before instructions
    body.append(r"\noindent\begin{minipage}{\linewidth}" +
                rf"\textbf{{{L['instructions']}:}} {esc(h.get('instructions') or default_instructions(lang, version))}" +
                r"\par\end{minipage}\par\vspace{10pt}")
    q_space, p_space = QUESTION_SPACE_IN * space_scale, PART_SPACE_IN * space_scale
    num = 0
    if not summ:
        body.append(r"\begin{questions}")
    if summ:  # grouped by standard (in the order chosen), then by type
        for sc in std.get("codes", []):
            body.append(rf"\needspace{{8\baselineskip}}\par\addvspace{{6pt}}\noindent\textbf{{{esc(sc)} --- {esc(std['titles'].get(sc, ''))}}}\par\nopagebreak\vspace{{4pt}}")
            body.append(rf"\begin{{questions}}\setcounter{{question}}{{{num}}}")
            for qtype in QUESTION_TYPES:
                for p in [p for p in h["problems"] if p.get("std_code") == sc and p["type"] == qtype]:
                    num += 1
                    p["num"] = num
                    body.append(_question(p, q_space, p_space, L["tag_" + qtype], L))
            body.append(r"\end{questions}")
    else:
      for qtype in QUESTION_TYPES:  # every type is included; each problem carries its letter tag
        for p in [p for p in h["problems"] if p["type"] == qtype]:
            num += 1
            p["num"] = num
            body.append(_question(p, q_space, p_space, L["tag_" + qtype], L))
    if not summ:
        body.append(r"\end{questions}")
    if include_key and (version == "preparation" or (version in ("quest1", SUMMATIVE) and h.get("with_key"))):  # Quest 1 key is optional
        body.append(r"\newpage")
        body.append(rf"\begin{{center}}{{\Large\bfseries {esc(L['key'])}}}\end{{center}}")
        for p in sorted(h["problems"], key=lambda q: q.get("num", 0)):
            body.append(r"\needspace{6\baselineskip}")
            lab = ""
            body.append(rf"\noindent\textbf{{{L['problem']} {p['num']}.}} \typetag{{{L['tag_' + p['type']]}}}{lab}"
                        rf"\hfill{{\small {esc(p['subskill_code'])}}}\par\vspace{{2pt}}")
            body.append(p.get("solution", "") + "\n\\par\\vspace{3pt}")
            body.append(rf"\noindent\textbf{{{L['answer']}:}} {p.get('answer', '')}\par")
            body.append(r"\vspace{6pt}\noindent\rule{\linewidth}{0.3pt}\par\vspace{6pt}")
    body.append(r"\end{document}")
    return "\n".join(body) + "\n"


# ------------------------------------------------------------------
# Compiling, page fitting, previews
# ------------------------------------------------------------------
def find_pdflatex():
    cands = [shutil.which("pdflatex"), "/Library/TeX/texbin/pdflatex",
             "/opt/homebrew/bin/pdflatex", "/usr/local/bin/pdflatex"]
    cands += sorted(glob.glob("/usr/local/texlive/*/bin/*/pdflatex"), reverse=True)
    return next((c for c in cands if c and os.path.exists(c)), None)


def _error_excerpt(log):
    lines = log.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("!"):
            return "\n".join(lines[i:i + 8])
    return "\n".join(lines[-15:])


def _pdflatex(tex, runs=2, timeout=180):
    """Returns (pdf_bytes or None, error_text, page_count)."""
    exe = find_pdflatex()
    if not exe:
        return None, ("LaTeX isn't installed where the app runs, so only the .tex file is available "
                      "(open it in TeXstudio to make the PDF)."), 0
    with tempfile.TemporaryDirectory() as d:
        src = pathlib.Path(d) / "handout.tex"
        src.write_text(tex, encoding="utf-8")
        env = dict(os.environ, PATH=str(pathlib.Path(exe).parent) + os.pathsep + os.environ.get("PATH", ""))
        rc = 1
        for _ in range(runs):
            try:
                rc = subprocess.run([exe, "-interaction=nonstopmode", "-halt-on-error", "handout.tex"],
                                    cwd=d, capture_output=True, timeout=timeout, env=env).returncode
            except subprocess.TimeoutExpired:
                return None, "pdflatex timed out.", 0
            if rc:
                break
        logf, pdf = src.with_suffix(".log"), src.with_suffix(".pdf")
        log = logf.read_text(errors="replace") if logf.exists() else ""
        m = re.search(r"Output written on .*?\((\d+) pages?", log)
        pages = int(m.group(1)) if m else 0
        if rc == 0 and pdf.exists():
            return pdf.read_bytes(), "", pages
        return None, _error_excerpt(log), pages


def compile_pdf(tex, runs=2, timeout=180):
    pdf, err, _ = _pdflatex(tex, runs, timeout)
    return pdf, err


def problem_compiles(p, course="calc1", lang="en"):
    std = {"code": "S-0", "title": "check", "sections": "", "description": "", "subskills": []}
    h = {"course": course, "std": std, "version": "preparation", "lang": lang, "problems": [dict(p)]}
    pdf, err, _ = _pdflatex(build_tex(h), runs=1, timeout=60)
    return pdf is not None, err


def fit_preparation(h, target_pages=2, steps=4):
    """Largest answer-space scale (0..1) that keeps Preparation's questions on
    `target_pages` pages (or on as few pages as the content allows at 12 pt)."""
    if not find_pdflatex():
        return 0.5

    def pages(s):
        return _pdflatex(build_tex(h, s, include_key=False), runs=1, timeout=90)[2] or 99
    if pages(1.0) <= target_pages:
        return 1.0
    floor_pages = pages(0.0)
    target = max(target_pages, floor_pages)
    if floor_pages > target_pages:      # content needs more pages at full print size
        if pages(1.0) <= target:
            return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(steps):
        mid = (lo + hi) / 2
        if pages(mid) <= target:
            lo = mid
        else:
            hi = mid
    return round(lo, 3)


def build_files(h):
    """Final .tex and .pdf for one handout. Returns dict with files, errors, scale."""
    scale = fit_preparation(h) if h["version"] == "preparation" else 1.0
    tex = build_tex(h, scale)
    base = base_name(h)
    files = {f"{base}.tex": tex}
    pdf, err, pages = _pdflatex(tex)
    if pdf:
        files[f"{base}.pdf"] = pdf
    return {"base": base, "files": files, "error": err if not pdf else "", "pages": pages, "scale": scale}


def pdf_page_images(pdf_bytes, dpi=70):
    """PNG bytes for each page (needs pdftoppm); empty list if unavailable."""
    exe = shutil.which("pdftoppm")
    if not exe or not pdf_bytes:
        return []
    with tempfile.TemporaryDirectory() as d:
        src = pathlib.Path(d) / "h.pdf"
        src.write_bytes(pdf_bytes)
        subprocess.run([exe, "-png", "-r", str(dpi), str(src), str(pathlib.Path(d) / "p")],
                       capture_output=True, timeout=60)
        return [f.read_bytes() for f in sorted(pathlib.Path(d).glob("p-*.png"),
                                               key=lambda f: int(f.stem.split("-")[-1]))]


def base_name(h):
    import datetime
    v = LABELS["en"][h["version"]].replace(" ", "_")
    return f"{datetime.date.today().isoformat()}_{COURSES[h['course']]['code'].replace(' ', '')}_{h['std']['code']}_{v}_{h['lang']}"
