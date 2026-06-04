# -*- coding: utf-8 -*-
"""
exam_solver.py  –  Módulo auxiliar de JARVIS para exámenes y formularios.

Expone tres acciones que el dispatcher de JARVIS puede invocar:

  • visual_click          → clic puntual en elemento descrito
  • exam_answer_and_click → responde UNA pregunta y hace clic
  • exam_solve_all        → resuelve TODO el examen automáticamente

El módulo importa directamente desde visual_click.py para evitar duplicación.
"""

from actions.visual_click import visual_click, exam_answer_and_click, exam_solve_all

__all__ = ["visual_click", "exam_answer_and_click", "exam_solve_all"]
