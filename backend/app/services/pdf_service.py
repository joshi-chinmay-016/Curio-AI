"""
Pure Python PDF generation service for Curio AI Gap Reports.

Zero external binary dependencies. Uses standard library zlib deflated streams
to generate professional, vector-clean, multi-page PDF documents compliant with PDF-1.4.
"""
from datetime import datetime
import io
import re
from typing import Any, Dict, List, Optional
import zlib


def _escape_pdf_str(text: str) -> str:
    """Escapes string characters for PDF text literals."""
    if text is None:
        return ""
    # Remove control characters and non-ascii / invalid chars for standard Helvetica
    clean = ""
    for ch in str(text):
        o = ord(ch)
        if o == 10 or o == 13:
            clean += " "
        elif o < 32 or o > 126:
            # Replace common unicode symbols with ascii equivalents
            if ch == "✓":
                clean += "[v]"
            elif ch == "—" or ch == "–":
                clean += "-"
            elif ch == "•":
                clean += "*"
            elif ch in "‘’":
                clean += "'"
            elif ch in "“”":
                clean += '"'
            else:
                clean += " "
        elif ch in "\\()":
            clean += "\\" + ch
        else:
            clean += ch
    return clean


class SimplePDFCanvas:
    """
    Lightweight, high-performance vector PDF canvas.
    Standard Letter page: 612 x 792 points. Margins: 40pt left/right, 40pt top/bottom.
    """
    def __init__(self, page_width: float = 612.0, page_height: float = 792.0):
        self.width = page_width
        self.height = page_height
        self.pages: List[bytes] = []
        self._current_page_ops: List[str] = []
        self._y = page_height - 50.0

    def new_page(self):
        if self._current_page_ops:
            self.pages.append("\n".join(self._current_page_ops).encode("latin1"))
        self._current_page_ops = []
        self._y = self.height - 50.0

    def check_page_break(self, needed_height: float = 40.0):
        if self._y - needed_height < 45.0:
            self.new_page()

    def set_fill_color(self, r: float, g: float, b: float):
        self._current_page_ops.append(f"{r:.3f} {g:.3f} {b:.3f} rg")

    def set_stroke_color(self, r: float, g: float, b: float):
        self._current_page_ops.append(f"{r:.3f} {g:.3f} {b:.3f} RG")

    def set_line_width(self, width: float):
        self._current_page_ops.append(f"{width:.2f} w")

    def draw_rect(self, x: float, y: float, w: float, h: float, fill: bool = True, stroke: bool = False):
        op = "b" if (fill and stroke) else ("f" if fill else "s")
        self._current_page_ops.append(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re {op}")

    def draw_line(self, x1: float, y1: float, x2: float, y2: float):
        self._current_page_ops.append(f"{x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l s")

    def draw_text(
        self,
        x: float,
        y: float,
        text: str,
        font: str = "/F1",
        size: float = 10.0,
        r: float = 0.059,
        g: float = 0.169,
        b: float = 0.290,
    ):
        clean = _escape_pdf_str(text)
        self.set_fill_color(r, g, b)
        self._current_page_ops.append(f"BT {font} {size:.1f} Tf {x:.2f} {y:.2f} Td ({clean}) Tj ET")

    def wrap_text(self, text: str, max_chars: int = 80) -> List[str]:
        if not text:
            return []
        lines = []
        for raw_line in str(text).split("\n"):
            words = raw_line.split(" ")
            current_line = []
            current_len = 0
            for word in words:
                if not word:
                    continue
                if current_len + len(word) + 1 <= max_chars:
                    current_line.append(word)
                    current_len += len(word) + 1
                else:
                    if current_line:
                        lines.append(" ".join(current_line))
                    current_line = [word]
                    current_len = len(word)
            if current_line:
                lines.append(" ".join(current_line))
        return lines

    def render_pdf_bytes(self) -> bytes:
        if self._current_page_ops or not self.pages:
            self.pages.append("\n".join(self._current_page_ops).encode("latin1"))

        objects: List[bytes] = []

        # Obj 1: Catalog
        objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")

        # Obj 2: Pages root placeholder (will rebuild with count and kids)
        # Font definitions:
        # F1 = Helvetica (Regular)
        # F2 = Helvetica-Bold
        # F3 = Courier (Monospace)
        font_f1 = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
        font_f2 = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"
        font_f3 = b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"

        font_f1_idx = 3
        font_f2_idx = 4
        font_f3_idx = 5

        # We will append pages and their contents sequentially
        # Structure:
        # Obj 1: Catalog
        # Obj 2: Pages container
        # Obj 3, 4, 5: Fonts (F1, F2, F3)
        # Page 1 -> Page Obj, Content Stream Obj
        # Page 2 -> Page Obj, Content Stream Obj ...

        objects.append(b"") # Pages container placeholder at index 1 (obj 2)
        objects.append(font_f1) # obj 3
        objects.append(font_f2) # obj 4
        objects.append(font_f3) # obj 5

        page_refs = []
        current_obj_num = 6

        page_objs_data = []

        for p_bytes in self.pages:
            page_obj_num = current_obj_num
            stream_obj_num = current_obj_num + 1
            current_obj_num += 2

            page_refs.append(f"{page_obj_num} 0 R".encode("latin1"))

            page_dict = (
                f"<< /Type /Page /Parent 2 0 R "
                f"/MediaBox [0 0 {self.width:.1f} {self.height:.1f}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> "
                f"/Contents {stream_obj_num} 0 R >>"
            ).encode("latin1")

            compressed = zlib.compress(p_bytes)
            stream_dict = (
                f"<< /Length {len(compressed)} /Filter /FlateDecode >>\nstream\n".encode("latin1")
                + compressed
                + b"\nendstream"
            )

            page_objs_data.append((page_dict, stream_dict))

        # Rebuild Obj 2 (Pages root)
        kids_str = b" ".join(page_refs)
        pages_root = f"<< /Type /Pages /Kids [{kids_str.decode('latin1')}] /Count {len(self.pages)} >>".encode("latin1")
        objects[1] = pages_root

        # Flatten all objects into final list
        all_objects = [objects[0], objects[1], objects[2], objects[3], objects[4]]
        for p_dict, s_dict in page_objs_data:
            all_objects.append(p_dict)
            all_objects.append(s_dict)

        # Assemble PDF with cross-reference table
        output = bytearray()
        output.extend(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")

        offsets = [0]
        cur_offset = len(output)

        for i, obj_content in enumerate(all_objects, start=1):
            offsets.append(cur_offset)
            header = f"{i} 0 obj\n".encode("latin1")
            footer = b"\nendobj\n"
            block = header + obj_content + footer
            output.extend(block)
            cur_offset = len(output)

        # Xref Table
        xref_offset = len(output)
        output.extend(f"xref\n0 {len(offsets)}\n".encode("latin1"))
        output.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            output.extend(f"{off:010d} 00000 n \n".encode("latin1"))

        # Trailer
        trailer = (
            f"trailer\n"
            f"<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n"
            f"{xref_offset}\n"
            f"%%EOF"
        ).encode("latin1")
        output.extend(trailer)

        return bytes(output)


def generate_gap_report_pdf(
    report_dict: Dict[str, Any],
    topic_name: str = "Concept Explanation",
    session_id: str = "",
) -> bytes:
    """
    Renders an editorial Curio AI Gap Report as a polished, professional PDF.
    
    Includes:
    - Curio AI Header & Branding with Session Metadata
    - Score & Mastery Level Summary Cards
    - Concepts Mastered & Strong Pillars
    - Knowledge Gaps & Misconceptions (Prioritized High/Med/Low)
    - Concept-Wise Assessments (Definition, Mechanism, Application, Edge Cases)
    - Personalized Learning Roadmap & Recommended Next Steps
    """
    canvas = SimplePDFCanvas(page_width=612.0, page_height=792.0)
    left_m = 44.0
    right_m = 612.0 - 44.0
    content_w = right_m - left_m

    understanding_score = report_dict.get("understanding_score", 0.0)
    mastery_level = str(report_dict.get("mastery_level", "DEVELOPING")).upper()
    version_num = report_dict.get("version_number", 1)
    created_at_raw = report_dict.get("created_at")
    date_str = datetime.now().strftime("%B %d, %Y")
    if created_at_raw:
        try:
            if isinstance(created_at_raw, str):
                dt = datetime.fromisoformat(created_at_raw.replace("Z", "+00:00"))
                date_str = dt.strftime("%B %d, %Y")
            elif isinstance(created_at_raw, datetime):
                date_str = created_at_raw.strftime("%B %d, %Y")
        except Exception:
            pass

    # Header Bar
    # Ice top bar
    canvas.set_fill_color(0.910, 0.933, 0.953) # Curio Ice #E8EEF3
    canvas.draw_rect(left_m, canvas._y - 35, content_w, 40, fill=True, stroke=False)

    # Brand Title
    canvas.draw_text(left_m + 12, canvas._y - 12, "CURIO AI", font="/F2", size=13, r=0.059, g=0.169, b=0.290)
    canvas.draw_text(left_m + 80, canvas._y - 12, "|  FEYNMAN GAP REPORT", font="/F1", size=10, r=0.227, g=0.388, b=1.0)
    canvas.draw_text(right_m - 120, canvas._y - 12, f"VERSION v{version_num}", font="/F3", size=9, r=0.4, g=0.45, b=0.5)

    canvas._y -= 52

    # Report Title
    canvas.draw_text(left_m, canvas._y, f"Topic: {topic_name}", font="/F2", size=18, r=0.059, g=0.169, b=0.290)
    canvas._y -= 16

    metadata_line = f"Generated: {date_str}   |   Session ID: {session_id[:8]}...{session_id[-4:] if len(session_id) > 12 else session_id}"
    canvas.draw_text(left_m, canvas._y, metadata_line, font="/F3", size=9, r=0.45, g=0.52, b=0.6)
    canvas._y -= 22

    # Divider line
    canvas.set_stroke_color(0.769, 0.804, 0.839) # #C4CDD6
    canvas.set_line_width(1.0)
    canvas.draw_line(left_m, canvas._y, right_m, canvas._y)
    canvas._y -= 24

    # 1. Executive Summary Cards (Score & Mastery)
    card_w = (content_w - 16) / 2
    card_h = 56.0

    # Left card: Understanding Score
    canvas.set_fill_color(0.97, 0.98, 1.0)
    canvas.set_stroke_color(0.227, 0.388, 1.0)
    canvas.set_line_width(1.2)
    canvas.draw_rect(left_m, canvas._y - card_h, card_w, card_h, fill=True, stroke=True)
    canvas.draw_text(left_m + 12, canvas._y - 18, "UNDERSTANDING SCORE", font="/F3", size=8, r=0.227, g=0.388, b=1.0)
    score_display = f"{int(round(understanding_score)) if understanding_score > 1 else int(round(understanding_score * 100))}/100"
    canvas.draw_text(left_m + 12, canvas._y - 44, score_display, font="/F2", size=22, r=0.059, g=0.169, b=0.290)

    # Right card: Mastery Level
    right_card_x = left_m + card_w + 16
    canvas.set_fill_color(0.97, 0.98, 1.0)
    canvas.set_stroke_color(0.059, 0.169, 0.290)
    canvas.set_line_width(1.2)
    canvas.draw_rect(right_card_x, canvas._y - card_h, card_w, card_h, fill=True, stroke=True)
    canvas.draw_text(right_card_x + 12, canvas._y - 18, "MASTERY EVALUATION", font="/F3", size=8, r=0.059, g=0.169, b=0.290)
    canvas.draw_text(right_card_x + 12, canvas._y - 44, mastery_level, font="/F2", size=18, r=0.059, g=0.169, b=0.290)

    canvas._y -= (card_h + 24)

    # 2. Strengths & Mastered Concepts
    strengths = report_dict.get("strengths") or []
    concepts_mastered = report_dict.get("concepts_mastered") or []

    canvas.check_page_break(50)
    canvas.draw_text(left_m, canvas._y, "1. DEMONSTRATED STRENGTHS & PILLARS", font="/F2", size=12, r=0.059, g=0.169, b=0.290)
    canvas._y -= 14

    all_strengths = []
    for s in strengths:
        if s and s not in all_strengths:
            all_strengths.append(str(s))
    for c in concepts_mastered:
        formatted = f"Mastered Concept: {c}"
        if formatted not in all_strengths:
            all_strengths.append(formatted)

    if not all_strengths:
        all_strengths = ["Foundation established during the initial Feynman dialogue."]

    for item in all_strengths[:6]:
        canvas.check_page_break(20)
        wrapped = canvas.wrap_text(item, max_chars=75)
        for i, line in enumerate(wrapped):
            prefix = "[v] " if i == 0 else "    "
            canvas.draw_text(left_m + 8, canvas._y, f"{prefix}{line}", font="/F1", size=9.5, r=0.1, g=0.45, b=0.2)
            canvas._y -= 13
        canvas._y -= 2

    canvas._y -= 14

    # 3. Knowledge Gaps & Misconceptions
    high_gaps = report_dict.get("high_priority_learning_gaps") or []
    med_gaps = report_dict.get("medium_priority_learning_gaps") or []
    low_gaps = report_dict.get("low_priority_learning_gaps") or []
    misconceptions = report_dict.get("misconceptions_detected") or []

    canvas.check_page_break(50)
    canvas.draw_text(left_m, canvas._y, "2. IDENTIFIED KNOWLEDGE GAPS & MISCONCEPTIONS", font="/F2", size=12, r=1.0, g=0.42, b=0.1) # #FF6B1A
    canvas._y -= 14

    gap_entries = []
    for g in high_gaps:
        gap_entries.append(("HIGH", str(g)))
    for m in misconceptions:
        gap_entries.append(("MISCONCEPTION", str(m)))
    for g in med_gaps:
        gap_entries.append(("MEDIUM", str(g)))
    for g in low_gaps:
        gap_entries.append(("LOW", str(g)))

    if not gap_entries:
        canvas.draw_text(left_m + 8, canvas._y, "No major misconceptions or structural gaps detected. Strong foundational understanding.", font="/F1", size=9.5, r=0.3, g=0.35, b=0.4)
        canvas._y -= 16
    else:
        for severity, gap_text in gap_entries[:8]:
            canvas.check_page_break(24)
            wrapped = canvas.wrap_text(gap_text, max_chars=70)
            tag_color = (0.9, 0.25, 0.1) if severity in ["HIGH", "MISCONCEPTION"] else (0.8, 0.5, 0.1)
            for i, line in enumerate(wrapped):
                if i == 0:
                    canvas.draw_text(left_m + 8, canvas._y, f"[{severity}]", font="/F2", size=8.5, r=tag_color[0], g=tag_color[1], b=tag_color[2])
                    canvas.draw_text(left_m + 95, canvas._y, line, font="/F1", size=9.5, r=0.15, g=0.2, b=0.25)
                else:
                    canvas.draw_text(left_m + 95, canvas._y, line, font="/F1", size=9.5, r=0.15, g=0.2, b=0.25)
                canvas._y -= 13
            canvas._y -= 3

    canvas._y -= 14

    # 4. Concept-Wise Assessments (Detailed Breakdown)
    concept_assessments = report_dict.get("concept_assessments") or []
    if concept_assessments:
        canvas.check_page_break(60)
        canvas.draw_text(left_m, canvas._y, "3. CONCEPT-WISE MASTERY BREAKDOWN", font="/F2", size=12, r=0.059, g=0.169, b=0.290)
        canvas._y -= 14

        for ca in concept_assessments[:5]:
            canvas.check_page_break(40)
            c_name = ca.get("concept") or ca.get("name") or "Sub-Concept"
            c_level = ca.get("mastery_level") or "DEVELOPING"
            c_score = ca.get("score", 0.0)
            c_desc = ca.get("notes") or ca.get("description") or ca.get("gap_details") or ""

            score_str = f"{int(round(c_score * 100))}%" if c_score <= 1.0 else f"{int(round(c_score))}%"
            canvas.draw_text(left_m + 8, canvas._y, f"* {c_name} ({score_str} - {c_level})", font="/F2", size=9.5, r=0.059, g=0.169, b=0.290)
            canvas._y -= 13

            if c_desc:
                for d_line in canvas.wrap_text(c_desc, max_chars=75):
                    canvas.check_page_break(16)
                    canvas.draw_text(left_m + 20, canvas._y, d_line, font="/F1", size=9.0, r=0.35, g=0.4, b=0.45)
                    canvas._y -= 12
            canvas._y -= 3

        canvas._y -= 14

    # 5. Personalized Learning Roadmap & Next Steps
    roadmap = report_dict.get("personalized_roadmap") or []
    if roadmap:
        canvas.check_page_break(50)
        canvas.draw_text(left_m, canvas._y, "4. RECOMMENDED NEXT STEPS & ACTION PLAN", font="/F2", size=12, r=0.227, g=0.388, b=1.0) # #3A63FF
        canvas._y -= 14

        for step in roadmap[:4]:
            canvas.check_page_break(30)
            if isinstance(step, dict):
                title = step.get("title") or step.get("step") or "Action Item"
                rationale = step.get("rationale") or step.get("description") or ""
            else:
                title = str(step)
                rationale = ""

            canvas.draw_text(left_m + 8, canvas._y, f"-> {title}", font="/F2", size=9.5, r=0.059, g=0.169, b=0.290)
            canvas._y -= 13

            if rationale:
                for r_line in canvas.wrap_text(rationale, max_chars=75):
                    canvas.check_page_break(16)
                    canvas.draw_text(left_m + 22, canvas._y, r_line, font="/F1", size=9.0, r=0.35, g=0.4, b=0.45)
                    canvas._y -= 12
            canvas._y -= 4

    # Footer note at the bottom
    canvas.check_page_break(25)
    canvas.set_stroke_color(0.85, 0.88, 0.92)
    canvas.draw_line(left_m, canvas._y, right_m, canvas._y)
    canvas._y -= 12
    canvas.draw_text(
        left_m,
        canvas._y,
        "Curio AI Feynman Learning Laboratory -- Generated automatically from Socratic conversational dialogue.",
        font="/F3",
        size=8,
        r=0.5,
        g=0.55,
        b=0.6,
    )

    return canvas.render_pdf_bytes()

