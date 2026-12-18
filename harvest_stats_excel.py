"""Harvest statistics workbook: one harvest report + a boundary layer -> an Excel workbook of areas per boundary unit.

Dependencies: the same as preprocess_classified.py (imported from the same folder) plus openpyxl:
    pip install numpy rasterio shapely pyogrio pyproj openpyxl          (optional: psutil)

Inputs
  BOUNDARY : polygons with one or more attribute fields that name the units (for example a larger unit
             and a smaller unit inside it). The user chooses 1 or more fields as LEVELS, from the largest
             unit inwards; every distinct combination of the chosen values is one row of the table.
             It may also be ONE FILE PER LEVEL (several files, or the folder that holds them), or one file with
             the levels stacked under each other: the tool orders the levels (fewest polygons = largest unit),
             finds the name field of each file and joins them. When every smallest unit lies in one bigger
             unit, each takes that unit's name. When the levels cross (a smallest unit lies in two or more
             bigger units), the units are cut along the bigger units' lines: every piece is a row with its
             exact name at every level, and land inside a bigger unit but in no smaller unit is a row too.
             The joined layer is saved as <output name>_boundary_levels.gpkg.
  REPORT   : one harvest report (polygons with a class field, `predicted` by default): 81 = remaining
             cane, 82 = harvested, any other code is kept as its own column and counted as remaining.
             A report after the first one may be CUMULATIVE (it covers the whole crop again; its 82 is
             everything harvested so far) or INCREMENTAL (it covers only the cane that was remaining in the
             report before; its 82 is the harvest since then). The tool tells them apart by the area.
  PREVIOUS : the workbook this tool wrote for the report before (optional). Its history is read from a
             very hidden sheet, so old reports are never recomputed.
  FIELDS   : the field survey layer (optional). The workbook then has one more sheet, 'Field data': one row per
             field id with the field's attributes, its areas per report, a harvest status and the dates the
             harvest started and was completed. The id column and the columns are found (or given); an id that
             starts again in each mill or group is found as two columns (find_field_id); a later report of the
             season uses the layer stored in the previous workbook. The survey may also be the boundary: then
             the levels are its id (question mode offers this for a layer that looks like a field survey).
Steps
  1. Both layers are read (dirty shapes are repaired, NOTE lines say what was done) and projected to the
     chosen projected CRS (default: UTM zone of the report). Boundary polygons that overlap: the first
     polygon in file order keeps the shared part (each piece of crop is counted once).
  2. A crop polygon lying inside one boundary polygon is assigned whole; a polygon crossing a boundary
     edge is intersected. Crop outside every boundary polygon is kept as "(outside the boundary)".
  3. Areas per row and class code, in the chosen unit, full precision; rounded only for display.
  4. The new report is added to the history of the previous workbook (checks: same unit, projection and
     level fields; the date is new and later; cumulative or incremental is told from the area and, for an
     incremental report, the harvest of the earlier reports is carried over) and the workbook is written: Dashboard, Stats, Pivot (a real
     pivot table on Stats), the hidden sheet with the numbers of the charts, hidden data sheet.
  5. Written under a temporary name and swapped in at the end. The workbook is in English or Thai (--language; all
     texts in TEXTS; --language both writes the two from one run: <out>_en.xlsx and <out>_th.xlsx), areas are
     shown with AREA_DECIMALS (2) decimals, and the cells derived from other cells (total harvested / remaining,
     %, Totals, dashboard and chart numbers) are live Excel formulas saved with their results.

Run without arguments (or with --ask) for questions; every answer is also a flag:
    python harvest_stats_excel.py --boundary units.shp --levels FIELD1,FIELD2 --report report.shp
    python harvest_stats_excel.py --boundary region.shp district.shp (or a folder) --report report.shp
        [--level-titles "Title 1,Title 2"] [--date 2026-01-12] [--previous last_stats.xlsx]
        [--class-field predicted] [--unit acres|hectares|rai|m2|km2] [--utm 47N | EPSG:32647]
        [--allow-non-utm] [--out stats.xlsx] [--no-pivot] [--boundary-layer NAME] [--report-layer NAME]
        [--fields survey.shp] [--fields-layer NAME] [--field-id COLUMN | GROUP,ID] [--field-columns a,b,c]
        [--language en|th|both] [--decimals 2]
    python harvest_stats_excel.py --boundary survey.shp --fields survey.shp --report report.shp
"""
import argparse
import contextlib
import copy
import datetime as dt
import hashlib
import json
import functools
import math
import os
import re
import sys
import threading
import time
import unicodedata
import warnings
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import preprocess_classified as pc  # noqa: E402  (checks numpy, shapely, pyogrio, pyproj)
except ModuleNotFoundError as _e:
    if _e.name != "preprocess_classified":
        raise
    sys.exit("ERROR: preprocess_classified.py was not found. Put preprocess_classified.py in the same folder "
             "as this file.")
try:
    import openpyxl  # noqa: E402
except ImportError:
    sys.exit("ERROR: python package 'openpyxl' is missing. Install it with: pip install openpyxl   "
             "(or: conda install -c conda-forge openpyxl)")

import numpy as np  # noqa: E402
import pyogrio  # noqa: E402
import pyogrio.raw  # noqa: E402
import pyproj  # noqa: E402
import shapely  # noqa: E402
from shapely import STRtree  # noqa: E402
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, Cell  # noqa: E402
from openpyxl.chart import BarChart, DoughnutChart, LineChart, Reference  # noqa: E402
from openpyxl.chart.label import DataLabelList  # noqa: E402
from openpyxl.chart.shapes import GraphicalProperties  # noqa: E402
from openpyxl.chart.text import RichText  # noqa: E402
from openpyxl.drawing.line import LineProperties  # noqa: E402
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor  # noqa: E402
from openpyxl.drawing.text import CharacterProperties, Font as DFont, Paragraph, ParagraphProperties  # noqa: E402
from openpyxl.drawing.xdr import XDRPositiveSize2D  # noqa: E402
from openpyxl.formatting.rule import DataBarRule  # noqa: E402
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

UserError = pc.UserError
TOOL = "harvest_stats_excel"
FORMAT_VERSION = 1
DATA_SHEET = "_harvest_stats_data"
REMAIN, HARVEST = "81", "82"
OUTSIDE = "(outside the boundary)"
NO_VALUE = "(no value)"
OUTSIDE_KEY = "__outside__"           # key of the outside row in the hidden data
MIN_OUTSIDE = 0.001                    # outside crop above this (in the unit) gets its own row
TOTAL_TOL_REL, TOTAL_TOL_ABS = 1e-4, 0.01    # 0.01 % and 0.01 of the unit: change of a row's total crop
CHECK_TOL_REL = 1e-4                   # grand total of the table vs the report: OK within 0.01 %
HOME_DIR = ".harvest_stats_excel"
NOT_OURS = ("this workbook was not written by this tool or its hidden data sheet was removed")
# colours: official classes, then calm neutrals
C_REMAIN, C_HARVEST = "454B1B", "F89508"
C_OTHER = "8C8C8C"
C_INK, C_INK2, C_LINE = "1F2328", "5A6270", "D0D5DC"
C_HEAD, C_BAND, C_TOTAL, C_TILE = "2F3B2A", "F4F6F2", "E3E8DC", "F7F8F5"
C_NEG_FILL, C_NEG_INK = "FBE3E1", "9B1C1C"

# ---------------------------------------------------------------- language and decimals of the workbook
# Every visible text of the workbook comes from TEXTS below (English, Thai): a wording fix is one line. Names from
# the user's data (level values, field ids, attributes, level titles, file names) are never translated. The hidden
# data sheet and everything the tool reads back are the same in both languages. Console messages stay English.
LANGUAGES = {"en": "English", "th": "Thai"}
LANGUAGE_WORDS = {"en": "en", "english": "en", "eng": "en", "1": "en",
                  "th": "th", "thai": "th", "ไทย": "th", "ภาษาไทย": "th", "2": "th"}
LANG_FONTS = {"en": "Arial", "th": "Tahoma"}     # Tahoma: Thai letters on every Windows / Office installation
# 'both' = one run writes two workbooks, <name>_en.xlsx and <name>_th.xlsx, from the same numbers (language_paths)
BOTH = "both"
CHOICE_WORDS = dict(LANGUAGE_WORDS, **{"both": BOTH, "3": BOTH, "en+th": BOTH, "en,th": BOTH, "th+en": BOTH})
CHOICE_TEXT = {"en": "English", "th": "Thai", BOTH: "English and Thai (two workbooks)"}
AREA_DECIMALS = 2          # decimals SHOWN for every area in the workbook (all units); the values stay exact
MAX_DECIMALS = 6
_VIEW = {"lang": "en", "dec": AREA_DECIMALS}     # language and decimals of the workbook being written

TEXTS = {
    # sheet names (at most 31 characters, none of  [ ] : * ? / \ )
    "sheet_dashboard": ("Dashboard", "ภาพรวม"),
    "sheet_stats": ("Stats", "สถิติ"),
    "sheet_fields": ("Field data", "ข้อมูลแปลง"),
    "sheet_pivot": ("Pivot", "ตารางสรุป Pivot"),
    "sheet_chart": ("Chart data", "ข้อมูลกราฟ"),
    # units (the sentence text of the unit)
    "unit_acres": ("acres", "เอเคอร์"),
    "unit_hectares": ("hectares", "เฮกตาร์"),
    "unit_rai": ("rai", "ไร่"),
    "unit_m2": ("square metres", "ตารางเมตร"),
    "unit_km2": ("square kilometres", "ตารางกิโลเมตร"),
    # rows and cells
    "outside": ("(outside the boundary)", "(นอกขอบเขต)"),
    "no_value": ("(no value)", "(ไม่มีค่า)"),
    "outside_fields": ("(outside the field survey)", "(นอกแปลงสำรวจ)"),
    "blank": ("(blank)", "(ว่าง)"),
    "totals": ("Totals", "รวม"),
    "others": ("Others ({n})", "อื่น ๆ ({n})"),
    "others_prefix": ("Others (", "อื่น ๆ ("),
    # names of classes other than 81 / 82, as typed by the user (e.g. --class-names 282=Cloud): a name found here
    # (any case) is written in the workbook's language; any other name or a bare code stays as it is
    "cls_cloud": ("Cloud", "เมฆ"),
    "cls_clouds": ("Clouds", "เมฆ"),
    "cls_no_data": ("No Data", "ไม่มีข้อมูล"),
    "cls_nodata": ("NoData", "ไม่มีข้อมูล"),
    "cls_shadow": ("Shadow", "เงา"),
    "cls_cloud_shadow": ("Cloud Shadow", "เงาเมฆ"),
    "cls_smoke": ("Smoke", "ควัน"),
    "cls_haze": ("Haze", "หมอกควัน"),
    "cls_burnt": ("Burnt", "พื้นที่ถูกเผา"),
    "cls_burned": ("Burned", "พื้นที่ถูกเผา"),
    "cls_water": ("Water", "น้ำ"),
    "cls_bare": ("Bare Soil", "ดินเปล่า"),
    "cls_other": ("Other", "อื่น ๆ"),
    # column headers of 'Stats' and 'Field data'
    "h_total": ("Total Crop Area", "พื้นที่เพาะปลูกทั้งหมด"),
    "h_period": ("Crop Harvested on {d}", "พื้นที่เก็บเกี่ยวเมื่อ {d}"),
    "on_date": ("{name} on {d}", "{name} เมื่อ {d}"),
    "h_harvested": ("Total Harvested Crop ({d})", "พื้นที่เก็บเกี่ยวแล้วทั้งหมด ({d})"),
    "h_remaining": ("Total Remaining Crop ({d})", "พื้นที่คงเหลือทั้งหมด ({d})"),
    "h_harvested_pct": ("Total Harvested Crop % ({d})", "พื้นที่เก็บเกี่ยวแล้วทั้งหมด % ({d})"),
    "h_remaining_pct": ("Total Remaining Crop % ({d})", "พื้นที่คงเหลือทั้งหมด % ({d})"),
    "h_survey": ("Survey Area", "พื้นที่ตามการสำรวจ"),
    "h_crop_in_field": ("Crop Area in Field", "พื้นที่เพาะปลูกในแปลง"),
    "h_status": ("Harvest Status", "สถานะการเก็บเกี่ยว"),
    "h_start": ("Harvest Start Date", "วันที่เริ่มเก็บเกี่ยว"),
    "h_done": ("Harvest Completion Date", "วันที่เก็บเกี่ยวเสร็จ"),
    # harvest status of a field
    "st_none": ("No Sugarcane Detected", "ไม่พบอ้อย"),
    "st_not": ("Not Harvested", "ยังไม่เก็บเกี่ยว"),
    "st_being": ("Being Harvested", "กำลังเก็บเกี่ยว"),
    "st_done": ("Harvested", "เก็บเกี่ยวแล้ว"),
    "st_gone": ("Not in the field survey", "ไม่อยู่ในแปลงสำรวจ"),
    # 'Stats'
    "stats_line": ("All areas in {u}. Report date {d}.", "พื้นที่ทั้งหมดมีหน่วยเป็น{u} วันที่รายงาน {d}"),
    # 'Field data'
    "f_line1": ("All areas in {u}. Report date {d}. One row per field id of the field survey layer {name} (column "
                "{col}), also the fields without crop.",
                "พื้นที่ทั้งหมดมีหน่วยเป็น{u} วันที่รายงาน {d} หนึ่งแถวต่อรหัสแปลงหนึ่งรหัสของชั้นข้อมูลแปลงสำรวจ {name} "
                "(คอลัมน์ {col}) รวมแปลงที่ไม่มีพืชด้วย"),
    "f_line1_two": ("All areas in {u}. Report date {d}. One row per field of the field survey layer {name}; a field "
                    "is identified by the two columns {cols} together (the id starts again in each {group}). Also "
                    "the fields without crop.",
                    "พื้นที่ทั้งหมดมีหน่วยเป็น{u} วันที่รายงาน {d} หนึ่งแถวต่อแปลงหนึ่งแปลงของชั้นข้อมูลแปลงสำรวจ {name} "
                    "แปลงระบุด้วยสองคอลัมน์ {cols} ร่วมกัน (รหัสเริ่มใหม่ในแต่ละ {group}) รวมแปลงที่ไม่มีพืชด้วย"),
    "and": (" and ", " และ "),
    "f_line2": ("Harvest status: P = total harvested % rounded to a whole percent (other classes, e.g. cloud, count "
                "as not harvested). No crop in the field = '{none}'; P = 0: '{not_}'; P = 1 to 99: '{being}'; "
                "P = 100: '{done}'.",
                "สถานะการเก็บเกี่ยว: P = % ที่เก็บเกี่ยวแล้วทั้งหมด ปัดเป็นจำนวนเต็ม (คลาสอื่น เช่น เมฆ นับเป็นยังไม่เก็บเกี่ยว) "
                "ไม่มีพืชในแปลง = '{none}'; P = 0: '{not_}'; P = 1 ถึง 99: '{being}'; P = 100: '{done}'"),
    "f_line3": ("Harvest start date = the first report from which P stays at 1 or more; harvest completion date = "
                "the first report from which P stays at 100. Empty until then.",
                "วันที่เริ่มเก็บเกี่ยว = รายงานแรกที่ P มีค่าตั้งแต่ 1 ขึ้นไปตลอดมา; วันที่เก็บเกี่ยวเสร็จ = รายงานแรกที่ P เท่ากับ 100 "
                "ตลอดมา เว้นว่างไว้จนกว่าจะถึงเวลานั้น"),
    "f_line4": ("Crop the map finds outside every field of the survey is the row '{row}'.",
                "พืชที่แผนที่พบนอกแปลงสำรวจทุกแปลงอยู่ในแถว '{row}'"),
    "f_late": ("The previous workbook had no field data, so this sheet starts with the report of {d}: the per-field "
               "values of the {n} before it are not known. The harvest start and completion dates are found from "
               "{d} on, and the first 'Crop Harvested' column holds all the harvest up to {d}.",
               "สมุดงานก่อนหน้าไม่มีข้อมูลรายแปลง ชีตนี้จึงเริ่มจากรายงานวันที่ {d}: ไม่ทราบค่ารายแปลงของรายงาน "
               "{k} ครั้งก่อนหน้า วันที่เริ่มเก็บเกี่ยวและวันที่เก็บเกี่ยวเสร็จนับตั้งแต่ {d} และคอลัมน์ 'พื้นที่เก็บเกี่ยวเมื่อ' "
               "คอลัมน์แรกรวมการเก็บเกี่ยวทั้งหมดจนถึง {d}"),
    # 'Pivot'
    "p_title": ("Harvest by {levels}", "การเก็บเกี่ยวแยกตาม {levels}"),
    "p_line1": ("Each row is one {t1}", "แต่ละแถวคือ {t1} หนึ่งหน่วย"),
    "p_line1b": ("; the rows under it are its {t2}", " แถวที่อยู่ข้างใต้คือ {t2} ภายในหน่วยนั้น"),
    "p_line1c": (". All areas in {u}. The last row is the whole area.",
                 " พื้นที่ทั้งหมดมีหน่วยเป็น{u} แถวสุดท้ายคือพื้นที่ทั้งหมด"),
    "p_line2": ("Columns: total crop area, the area harvested in each period (from the report before to that date), "
                "then the total harvested and the total remaining crop on {d}.",
                "คอลัมน์: พื้นที่เพาะปลูกทั้งหมด พื้นที่ที่เก็บเกี่ยวในแต่ละงวด (จากรายงานก่อนหน้าถึงวันนั้น) "
                "แล้วจึงเป็นพื้นที่เก็บเกี่ยวแล้วทั้งหมดและพื้นที่คงเหลือทั้งหมด ณ วันที่ {d}"),
    "p_line3": ("This is a pivot table on the sheet '{st}'. The % columns are on '{st}' (a sum of percentages has no "
                "meaning, so they are not fields of the pivot).",
                "นี่คือตาราง Pivot จากชีต '{st}' คอลัมน์ % อยู่ในชีต '{st}' (ผลรวมของเปอร์เซ็นต์ไม่มีความหมาย "
                "จึงไม่ได้ใส่ไว้ใน Pivot)"),
    "p_line4": ("Click a - or + beside a name to close or open it.",
                "คลิก - หรือ + ข้างชื่อเพื่อย่อหรือขยาย"),
    "p_sum": ("Sum of {h}", "ผลรวมของ {h}"),
    "p_grand": ("Grand Total", "ผลรวมทั้งหมด"),
    "p_values": ("Values", "ค่า"),
    # 'Dashboard'
    "d_title": ("Harvest monitoring dashboard", "แดชบอร์ดติดตามการเก็บเกี่ยว"),
    "d_span_n": ("Report {n} of the season ({d0} to {d1})", "รายงานครั้งที่ {n} ของฤดูกาล ({d0} ถึง {d1})"),
    "d_span_1": ("First report of the season", "รายงานครั้งแรกของฤดูกาล"),
    "d_band": ("Report date {d}   |   Areas in {u}   |   {span}", "วันที่รายงาน {d}   |   พื้นที่เป็น{u}   |   {span}"),
    "t_total": ("TOTAL CROP AREA", "พื้นที่เพาะปลูกทั้งหมด"),
    "t_harvested": ("HARVESTED SO FAR", "เก็บเกี่ยวแล้วถึงปัจจุบัน"),
    "t_remaining": ("REMAINING", "คงเหลือ"),
    "t_pace_latest": ("HARVEST PACE, LATEST PERIOD", "อัตราการเก็บเกี่ยว งวดล่าสุด"),
    "t_pace": ("HARVEST PACE", "อัตราการเก็บเกี่ยว"),
    "t_finish": ("ESTIMATED FINISH", "คาดว่าจะเก็บเกี่ยวเสร็จ"),
    "t_complete": ("Complete", "เก็บเกี่ยวเสร็จแล้ว"),
    "t_nothing_left": ("nothing left to harvest", "ไม่มีพืชเหลือให้เก็บเกี่ยว"),
    "t_second": ("known from the second report", "ทราบได้ตั้งแต่รายงานครั้งที่สอง"),
    "t_no_harvest": ("no harvest in the latest period", "ไม่มีการเก็บเกี่ยวในงวดล่าสุด"),
    "t_per_day": ("{u} per day over {days}", "{u}ต่อวัน ในช่วง {days}"),
    "t_about": ("about {days} at the latest pace", "ประมาณ {days} ตามอัตราล่าสุด"),
    "t_of_crop": (" of the crop", " ของพื้นที่เพาะปลูก"),          # after '12.3 %' (in a number format)
    "days": ("{n} days", "{n} วัน"),
    "day": ("{n} day", "{n} วัน"),
    "periods": ("{n} periods", "{n} งวด"),
    "period": ("{n} period", "{n} งวด"),
    "key_findings": ("Key findings", "ข้อสังเกตสำคัญ"),
    "c_progress": ("How far is the harvest? Share of the crop harvested so far",
                   "เก็บเกี่ยวไปแล้วเท่าไร? สัดส่วนพืชที่เก็บเกี่ยวแล้วถึงปัจจุบัน"),
    "c_report_date": ("Report date", "วันที่รายงาน"),
    "c_pace": ("Is it speeding up? {U} harvested per day in each period",
               "เก็บเกี่ยวเร็วขึ้นหรือไม่? {u}ที่เก็บเกี่ยวต่อวันในแต่ละงวด"),
    "c_period_end": ("Period ending on", "งวดที่สิ้นสุดวันที่"),
    "c_area": ("Where is the crop left? Harvested and remaining by {t1} ({u})",
               "พืชเหลืออยู่ที่ไหน? เก็บเกี่ยวแล้วและคงเหลือ แยกตาม {t1} ({u})"),
    "c_top": ("Which {t2} hold the most remaining crop? ({u})", "{t2} ใดมีพืชคงเหลือมากที่สุด? ({u})"),
    "d_second": ("The progress line and the harvest pace appear from the second report on.",
                 "กราฟความคืบหน้าและอัตราการเก็บเกี่ยวจะแสดงตั้งแต่รายงานครั้งที่สอง"),
    "d_table": ("Progress by {t1} (most remaining crop first)", "ความคืบหน้าแยกตาม {t1} (เรียงจากพืชคงเหลือมากที่สุด)"),
    "d_total_crop": ("Total crop ({u})", "พืชทั้งหมด ({u})"),
    "d_remaining": ("Remaining ({u})", "คงเหลือ ({u})"),
    "harvested_pct": ("Harvested %", "เก็บเกี่ยวแล้ว %"),
    "share_remaining": ("Share of the remaining crop", "สัดส่วนของพืชคงเหลือ"),
    "n_files": ("Report: {r}   |   Boundary: {b}", "รายงาน: {r}   |   ขอบเขต: {b}"),
    "n_previous": ("   |   Previous workbook: {p}", "   |   สมุดงานก่อนหน้า: {p}"),
    "n_projection": ("Projection for areas: {p}   |   Levels: {l}", "ระบบพิกัดสำหรับคำนวณพื้นที่: {p}   |   ระดับ: {l}"),
    "n_rules": ("Remaining = every class that is not harvested. Pace = area harvested in a period / its days. The "
                "finish date assumes the pace of the latest period.",
                "คงเหลือ = ทุกคลาสที่ยังไม่เก็บเกี่ยว อัตราการเก็บเกี่ยว = พื้นที่ที่เก็บเกี่ยวในงวด / จำนวนวันของงวด "
                "วันที่คาดว่าจะเก็บเกี่ยวเสร็จคิดจากอัตราของงวดล่าสุด"),
    "n_sheets": ("The charts read their numbers from the hidden sheet '{cd}'; the full table is on '{st}'.",
                 "กราฟอ่านตัวเลขจากชีตที่ซ่อนไว้ '{cd}' ตารางฉบับเต็มอยู่ในชีต '{st}'"),
    # key findings on the Dashboard
    "k_no_crop": ("The report holds no crop inside the boundary.", "รายงานไม่มีพืชภายในขอบเขต"),
    "k_complete": ("Harvest is complete: all {T} {u} of the crop are harvested on {d}.",
                   "เก็บเกี่ยวเสร็จแล้ว: พืชทั้งหมด {T} {u} เก็บเกี่ยวแล้ว ณ วันที่ {d}"),
    "k_progress": ("{p} of the crop is harvested ({H} of {T} {u}); {R} {u} remain on {d}.",
                   "เก็บเกี่ยวแล้ว {p} ของพืชทั้งหมด ({H} จาก {T} {u}) คงเหลือ {R} {u} ณ วันที่ {d}"),
    "k_latest": ("Latest period ({d0} to {d1}, {days}): {v} {u} harvested, {pace} {u} per day",
                 "งวดล่าสุด ({d0} ถึง {d1}, {days}): เก็บเกี่ยว {v} {u} เฉลี่ย {pace} {u}ต่อวัน"),
    "k_same": (", about the same pace as the period before ({prev})", " ใกล้เคียงกับงวดก่อนหน้า ({prev})"),
    "k_faster": (", {x} % faster than the period before ({prev})", " เร็วกว่างวดก่อนหน้า {x} % ({prev})"),
    "k_slower": (", {x} % slower than the period before ({prev})", " ช้ากว่างวดก่อนหน้า {x} % ({prev})"),
    "k_end": (".", ""),
    "k_forecast": ("At the pace of the latest period the remaining crop would be harvested in about {days}, around "
                   "{d} (an estimate, not a plan).",
                   "ตามอัตราของงวดล่าสุด พืชคงเหลือจะเก็บเกี่ยวเสร็จในประมาณ {days} ราววันที่ {d} (เป็นการประมาณ ไม่ใช่แผน)"),
    "k_stopped": ("No harvest was measured in the latest period, so no finish date can be estimated.",
                  "ไม่พบการเก็บเกี่ยวในงวดล่าสุด จึงประมาณวันที่เก็บเกี่ยวเสร็จไม่ได้"),
    "k_where": ("Where the work is left: {names} {hold} {s} % of the remaining crop ({v} {u}).",
                "งานที่เหลือ: {names} มีพืชคงเหลือ {s} % ของพื้นที่คงเหลือทั้งหมด ({v} {u})"),
    "k_best": ("Most advanced {t1}: {a} ({pa} harvested). Least advanced: {b} ({pb}).",
               "{t1} ที่เก็บเกี่ยวก้าวหน้าที่สุด: {a} (เก็บเกี่ยวแล้ว {pa}) ช้าที่สุด: {b} ({pb})"),
    "k_finest": ("Of the {n} {t} units with crop, {done} {v1} at least 95 % harvested and {low} {v2} below 50 %.",
                 "จาก {t} ที่มีพืช {n} หน่วย มี {done} หน่วยที่เก็บเกี่ยวแล้วอย่างน้อย 95 % และ {low} หน่วยที่เก็บเกี่ยวต่ำกว่า 50 %"),
    "k_other": ("The remaining crop includes {v} {u} of class {codes} (counted as not harvested).",
                "พืชคงเหลือรวมพื้นที่ {v} {u} ของคลาส {codes} (นับเป็นยังไม่เก็บเกี่ยว)"),
    "k_negative": ("Check: the harvested area went down in {n} (red cells on '{st}'); harvested crop cannot come back.",
                   "ตรวจสอบ: พื้นที่ที่เก็บเกี่ยวแล้วลดลงใน {n} (เซลล์สีแดงในชีต '{st}') พืชที่เก็บเกี่ยวแล้วไม่สามารถกลับมาได้"),
    # 'Chart data'
    "cd_note": ("Numbers behind the Dashboard charts (areas in {u}). Written by the tool; edit the {st} sheet, not "
                "this one.", "ตัวเลขของกราฟในแดชบอร์ด (พื้นที่เป็น{u}) เขียนโดยเครื่องมือ แก้ไขที่ชีต {st} ไม่ใช่ชีตนี้"),
    "cd_by1": ("Harvested and remaining by {t1}", "เก็บเกี่ยวแล้วและคงเหลือ แยกตาม {t1}"),
    "harvested": ("Harvested", "เก็บเกี่ยวแล้ว"),
    "remaining": ("Remaining", "คงเหลือ"),
    "total_crop": ("Total crop", "พืชทั้งหมด"),
    "cd_dates": ("Per report date", "ตามวันที่รายงาน"),
    "cd_so_far_pct": ("Harvested so far %", "เก็บเกี่ยวแล้วสะสม %"),
    "cd_in_period": ("Harvested in the period", "เก็บเกี่ยวในงวด"),
    "cd_so_far": ("Harvested so far", "เก็บเกี่ยวแล้วสะสม"),
    "cd_days": ("Days in the period", "จำนวนวันในงวด"),
    "cd_per_day": ("Harvested per day", "เก็บเกี่ยวต่อวัน"),
    "cd_total_at": ("Total crop on the date", "พืชทั้งหมด ณ วันที่รายงาน"),
    "cd_top": ("Top {n} {t2} by remaining crop", "{t2} {n} อันดับแรกที่มีพืชคงเหลือมากที่สุด"),
    "cd_top_head": ("{t2} ({t1})", "{t2} ({t1})"),
    # workbook properties
    "wb_title": ("Harvest statistics {d}", "สถิติการเก็บเกี่ยว {d}"),
    "wb_subject": ("Harvest statistics per boundary unit, report date {d}, areas in {u}",
                   "สถิติการเก็บเกี่ยวรายหน่วยขอบเขต วันที่รายงาน {d} พื้นที่เป็น{u}"),
}


def tr(key, **kw):
    """The text `key` of TEXTS in the language of the workbook being written, filled with kw."""
    text = TEXTS[key][1 if _VIEW["lang"] == "th" else 0]
    return text.format(**kw) if kw else text


def language_code(v, default=None):
    """'en' / 'th' from en, english, th, thai, 1, 2 ...; None (or default) for anything else."""
    if v is None:
        return default
    return LANGUAGE_WORDS.get(str(v).strip().casefold(), default)


def language_choice(v, default=None):
    """'en', 'th' or 'both' (both, 3, en+th ... as well as every word of language_code); None (or default) else."""
    if v is None:
        return default
    return CHOICE_WORDS.get(str(v).strip().casefold(), default)


def choice_languages(choice):
    """The languages written for a choice: ['en', 'th'] for 'both', else [choice]."""
    return ["en", "th"] if choice == BOTH else [choice]


LANG_TAIL = re.compile(r"[_-](en|th)$", re.IGNORECASE)


def language_paths(out):
    """The two workbooks of a 'both' run: the name given is the base, '_en' / '_th' is added before .xlsx. A name
    that already ends with _en or _th (or -en / -th, any case) loses that end first, so report_en.xlsx gives
    report_en.xlsx and report_th.xlsx, never report_en_en.xlsx. Returns (base path, {'en': path, 'th': path})."""
    out = Path(out)
    stem = LANG_TAIL.sub("", out.stem) or out.stem
    base = out.with_name(stem + out.suffix)
    return base, {lang: out.with_name(f"{stem}_{lang}{out.suffix}") for lang in ("en", "th")}


def default_choice(remembered=None, prev_meta=None):
    """The language offered by the questions: 'both' when the last run of this folder chose both or the previous
    workbook was written as one of a pair; else the previous workbook's language, else the remembered one."""
    if language_choice(remembered) == BOTH or (prev_meta or {}).get("languages"):
        return BOTH
    return language_code((prev_meta or {}).get("language")) or language_choice(remembered) or "en"


def default_decimals(unit):
    """Decimals shown when none are chosen: AREA_DECIMALS, but km2 keeps its own (6): with 2 most fields show 0.00."""
    unit = pc.get_unit(unit) if not hasattr(unit, "decimals") else unit
    return unit.decimals if unit.key == "km2" else AREA_DECIMALS


def check_decimals(v):
    """The number of decimals shown for areas, 0 to MAX_DECIMALS (UserError otherwise)."""
    try:
        d = int(str(v).strip())
    except (TypeError, ValueError):
        d = -1
    if not 0 <= d <= MAX_DECIMALS or str(v).strip().lstrip("+") != str(d):
        raise UserError(f"decimals must be a whole number from 0 to {MAX_DECIMALS} (got {v!r})")
    return d


@contextlib.contextmanager
def workbook_view(lang="en", decimals=AREA_DECIMALS):
    """Write the workbook in this language and with this number of decimals for areas."""
    old = dict(_VIEW)
    _VIEW.update(lang=lang if lang in LANGUAGES else "en", dec=AREA_DECIMALS if decimals is None else int(decimals))
    try:
        yield
    finally:
        _VIEW.update(old)


def class_name(name):
    """A class name typed by the user, in the workbook's language when TEXTS knows it ('Cloud' -> 'เมฆ' in Thai);
    otherwise (and any bare code such as '331') as it is."""
    if name is None or _VIEW["lang"] == "en":
        return name
    key = str(name).strip().casefold()
    for k, (en, th) in TEXTS.items():
        if k.startswith("cls_") and en.casefold() == key:
            return th
    return name


def unit_text(unit):
    """The unit as written in a sentence of the workbook ('acres', 'ไร่' ...)."""
    key = f"unit_{getattr(unit, 'key', unit)}"
    return tr(key) if key in TEXTS else getattr(unit, "text", str(unit))


def text_width(v):
    """Width of a value in characters as a column shows it: Thai tone marks and upper / lower vowels (combining
    marks) take no room of their own."""
    t = str(v)
    if t.isascii():
        return len(t)
    return sum(1 for ch in t if not unicodedata.combining(ch) and unicodedata.category(ch) != "Mn")


def n_days(n):
    return tr("day" if n == 1 else "days", n=f"{n:,}")


def sheet_name(key):
    return tr(key)


def warn(msgs, text):
    print(f"WARNING: {text}")
    msgs.append(text)


# ---------------------------------------------------------------- values, names, dates
def norm_value(v):
    """A field value as it is shown and stored: int, float or text; missing / NaN -> None."""
    if v is None:
        return None
    if isinstance(v, (bool, np.bool_)):
        return str(bool(v))
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        f = float(v)
        if not math.isfinite(f):
            return None
        return int(f) if f.is_integer() and abs(f) < 2 ** 53 else f
    if isinstance(v, bytes):
        v = v.decode("utf-8", "replace")
    s = str(v)
    return s


def code_text(v):
    """A class code as one text: 82, 82.0, '82', ' 82 ', '82.0' -> '82'; other text as it is (stripped);
    missing -> '(no value)'."""
    v = norm_value(v)
    if v is None or (isinstance(v, str) and not v.strip()):
        return NO_VALUE
    if isinstance(v, str):
        t = v.strip()
        if re.fullmatch(r"[+-]?\d+(\.0*)?", t):          # a whole number typed as text, e.g. from a text column
            return str(int(float(t)))
        return t
    return str(v)


def clean_text(s, limit=None):
    """Text safe for a cell: no control characters, one line, at most `limit` characters."""
    s = ILLEGAL_CHARACTERS_RE.sub("", str(s))
    s = re.sub(r"\s+", " ", s).strip()
    if limit and len(s) > limit:
        s = s[:limit - 3].rstrip() + "..."
    return s


def shown(v):
    """A level value as shown in a cell."""
    if v is None:
        return tr("no_value")
    return clean_text(v) if isinstance(v, str) else v


def natural_key(v):
    """Sort key: numbers first by value, then text in natural order (Block 2 before Block 10)."""
    if v is None:
        return (2, ())
    if isinstance(v, (int, float)):
        return (0, (float(v),))
    parts = re.split(r"(\d+)", str(v).casefold())
    return (1, tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts if p != ""))


def row_sort_key(key):
    return tuple(natural_key(v) for v in key)


SHEET_BAD = re.compile(r"[\[\]:*?/\\]")


def unique_headers(names):
    """Column headers unique without regard to case (an Excel table needs that): later ones get ' (2)'."""
    seen, out = set(), []
    for n in names:
        n = clean_text(n, 250) or "Column"
        cand, k = n, 2
        while cand.casefold() in seen:
            cand = f"{n} ({k})"
            k += 1
        seen.add(cand.casefold())
        out.append(cand)
    return out


DATE_ISO = re.compile(r"(?<!\d)(\d{4})[-_.](\d{2})[-_.](\d{2})(?!\d)")
DATE_DMY = re.compile(r"(?<!\d)(\d{2})[-_.](\d{2})[-_.](\d{4})(?!\d)")
DATE_COMPACT = re.compile(r"(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})(?!\d)")


def parse_date(text):
    """'2026-01-12' or '12-01-2026' (also with / or .) -> date; (None, hint) when it is not a date."""
    s = str(text).strip()
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        y, mo, d = (int(x) for x in m.groups())
    else:
        m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s)
        if not m:
            return None, "Type the date as YYYY-MM-DD or DD-MM-YYYY, e.g. 2026-01-12."
        d, mo, y = (int(x) for x in m.groups())
    try:
        return dt.date(y, mo, d), None
    except ValueError:
        return None, f"{s} is not a real date. Type it as YYYY-MM-DD or DD-MM-YYYY."


def dates_in_name(path):
    """Valid dates found in a file name, in the order they stand there, without repeats. Three ways of
    writing are known: 2026-01-15, 15-01-2026 (also with _ or .) and 20260115."""
    stem = Path(path).stem
    hits = []
    for rx, order in ((DATE_ISO, (0, 1, 2)), (DATE_DMY, (2, 1, 0)), (DATE_COMPACT, (0, 1, 2))):
        for m in rx.finditer(stem):
            g = m.groups()
            try:
                hits.append((m.start(), dt.date(int(g[order[0]]), int(g[order[1]]), int(g[order[2]]))))
            except ValueError:
                continue
    out = []
    for _, d in sorted(hits):
        if d not in out:
            out.append(d)
    return out


def dmy(d):
    """date or 'YYYY-MM-DD' -> 'DD-MM-YYYY'."""
    if isinstance(d, str):
        d = dt.date.fromisoformat(d)
    return d.strftime("%d-%m-%Y")


def file_sig(path):
    p = Path(path)
    try:
        st = p.stat()
        size = st.st_size
        if p.suffix.lower() == ".shp":
            size = sum(q.stat().st_size for q in pc.file_set(p, (".shp", ".shx", ".dbf")).values() if q.exists())
        return {"name": p.name, "size": size, "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime))}
    except OSError:
        return {"name": p.name}


# ---------------------------------------------------------------- reading layers
def layer_fields(path):
    """[(field name, distinct values, two example values)] of a layer, in file order."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        info = pc.vector_info(path)
        names = [str(n) for n in info.get("fields", [])]
        if not names:
            return []
        meta, _, _, data = pc.vector_read(path, read_geometry=False, columns=names)
    got = [str(x) for x in meta["fields"]]
    out = []
    for n in names:                                  # in the order of the layer
        col = data[got.index(n)]
        vals = [norm_value(v) for v in np.asarray(col, dtype=object)]
        distinct = sorted({v for v in vals if v is not None}, key=natural_key)
        out.append((n, len(distinct) + (1 if any(v is None for v in vals) else 0), distinct[:2]))
    return out


def field_list_lines(fields):
    lines = []
    for i, (n, k, ex) in enumerate(fields, 1):
        e = ", ".join(clean_text(x, 30) for x in ex)
        lines.append(f"   {i}) {n} ({pc.plural(k, 'value')}" + (f", e.g. {e})" if e else ")"))
    return lines


def read_polygons(path, columns, area_crs, what, assume_crs=None, workers=1, notes=None, part=None, counts=None):
    """(polygons in area_crs, row of each polygon, column arrays, layer crs) of a vector layer; dirty shapes
    repaired (pc.clean_polygons) and one NOTE with the counts. part = (first feature, number of features)
    reads only that slice; with `counts` (a dict) the repair counts are added to it and no NOTE is printed
    (the caller prints one for all the parts)."""
    kw = {} if part is None else {"skip_features": int(part[0]), "max_features": int(part[1])}
    try:
        meta, _, wkb, data = pc.vector_read(path, read_geometry=True, columns=list(columns), **kw)
    except UserError:
        raise
    except Exception as e:
        raise UserError(f"cannot read the {what} {Path(path).name} ({str(e).splitlines()[0][:200]}). {pc.FORMAT_HINT}")
    got = [str(x) for x in meta.get("fields", [])]
    data = [data[got.index(c)] for c in columns]
    g, bad = pc.from_wkb_safe(wkb)
    lcrs = meta.get("crs") or ("EPSG:4326" if pc.is_geojson(path) else None) or assume_crs
    if lcrs is None:
        raise UserError(f"the {what} {Path(path).name} has no coordinate system (.prj missing)")
    rep = {"unreadable": bad} if bad else {}
    keep = ~shapely.is_missing(g)
    keep[keep] = ~shapely.is_empty(g[keep])
    if keep.any() and pyproj.CRS(lcrs).is_geographic:
        x0, y0, x1, y1 = shapely.total_bounds(g[keep])
        if min(x0, x1) < -360 or max(x0, x1) > 360 or min(y0, y1) < -90.001 or max(y0, y1) > 90.001:
            why = ("says it is in degrees" if meta.get("crs") else
                   "has no coordinate system and was taken to be in degrees (WGS 84)")
            raise UserError(
                f"the {what} {Path(path).name} {why}, but its coordinates are not degrees (x from {x0:,.0f} to "
                f"{x1:,.0f}, y from {y0:,.0f} to {y1:,.0f}): they look like metres. Its coordinate system is "
                f"missing or wrong. Save the layer again with its real coordinate system (in QGIS: Export > Save "
                f"Features As, CRS = the projected one it was made in).")
    if keep.any() and pyproj.CRS(lcrs) != area_crs:
        g = g.copy()
        g[keep] = pc.project_geoms(g[keep], lcrs, area_crs, workers)
    parts, prow = pc.clean_polygons(g, workers, rep)
    if counts is not None:
        for k, v in rep.items():
            counts[k] = counts.get(k, 0) + v
        return parts, prow, data, lcrs
    note = pc.input_note(what, rep)
    if note and notes is not None:
        print(f"NOTE: {note}")
        notes.append(note)
    return parts, prow, data, lcrs


def layer_crs(path):
    return pc.vector_crs(path)


def layer_bounds(path):
    """Total bounds of a layer in its own CRS (None when it has no features)."""
    info = pc.vector_info(path)
    b = info.get("total_bounds")
    if b is None or not np.all(np.isfinite(b)):
        return None
    return tuple(float(v) for v in b)


def boundary_units(path, fields, area_crs, workers=1, notes=None, assume_crs=None):
    """Boundary polygons ready for assignment: (polygons, unit index of each, unit keys, overlap m2, n features).
    Overlaps between features: the first feature in file order keeps the shared part."""
    parts, prow, data, _ = read_polygons(path, fields, area_crs, "boundary", assume_crs, workers, notes)
    n = len(data[0]) if len(data) else 0
    cols = [np.asarray(c, dtype=object) for c in data]
    keys, merged = row_keys(cols, n)
    if len(fields) >= 2 and n >= 2:
        filled = [sum(v is not None for v in k) for k in keys]
        used = [f for j, f in enumerate(fields) if any(k[j] is not None for k in keys)]
        if max(filled) <= 1 and len(used) >= 2:
            raise UserError(
                f"the boundary layer does not hold the levels together: every polygon has a value in only one of "
                f"the level fields ({', '.join(fields)}) and the others are empty. This is what you get when separate "
                f"boundary layers (one per level) are stacked into one file. The tool needs ONE layer of the "
                f"smallest units in which every polygon carries the names of all its levels (for example each "
                f"{fields[-1]} polygon with its {' and '.join(fields[:-1])}). Make it with a spatial join (QGIS: "
                f"'Join attributes by location', or 'Intersection' of the layers) and run again.")
        empty = {f: sum(k[j] is None for k in keys) for j, f in enumerate(fields)}
        empty = {f: c for f, c in empty.items() if c}
        if empty and notes is not None:
            note = ("boundary: some polygons have no value in a level field (" +
                    ", ".join(f"{f}: {c:,} of {n:,}" for f, c in empty.items()) +
                    f"); they are shown as '{NO_VALUE}'. Check the boundary layer if this is not meant.")
            print(f"NOTE: {note}")
            notes.append(note)
    twin_note(merged, notes, "boundary", "level value", "unit")
    uniq = {}
    unit_of_row = np.array([uniq.setdefault(k, len(uniq)) for k in keys], dtype=np.int64)
    unit_keys = list(uniq)
    parts, prow, overlap = first_wins(parts, prow, workers)
    return parts, unit_of_row[prow], unit_keys, overlap, n


def row_keys(cols, n):
    """The key of every row (a tuple of its values in `cols`) and the texts merged: 'North', 'North ' and
    'north' are one value, written as it comes first. Returns (keys, {kept text: set of other spellings})."""
    first, merged = {}, {}

    def one(v):
        v = norm_value(v)
        if not isinstance(v, str):
            return v
        t = " ".join(v.split())
        if not t:
            return None
        known = first.setdefault(t.casefold(), t)
        if known != t or t != v:
            merged.setdefault(known, set()).add(v)
        return known
    return [tuple(one(c[i]) for c in cols) for i in range(n)], merged


def twin_note(merged, notes, what, value_word, unit_word):
    """One NOTE when values were written in more than one way (upper / lower case, spaces)."""
    twins = {k: v for k, v in merged.items() if len({x.strip() for x in v} | {k}) > 1}
    if twins and notes is not None:
        k = sorted(twins, key=str)[0]
        other = sorted(x.strip() for x in twins[k] if x.strip() != k)[0]
        note = (f"{what}: {pc.plural(len(twins), value_word)} written in more than one way (upper / lower "
                f"case), e.g. '{k}' and '{other}'; each is treated as one {unit_word}, named as it is written first.")
        print(f"NOTE: {note}")
        notes.append(note)


def first_wins(parts, prow, workers=1):
    """Polygons that overlap: the first polygon in file order keeps the shared part (parts are in row order).
    Returns (parts, row of each part, area cut away in m2)."""
    overlap = 0.0
    if len(parts) > 1:
        pairs = pc._real_overlaps(parts, pc.NOISE_M2, workers=workers)
        if len(pairs):
            earlier = {}
            for a, b in pairs:            # a < b: a comes first in file order (parts are in row order)
                if prow[a] != prow[b]:
                    earlier.setdefault(int(b), []).append(int(a))
            parts = parts.copy()
            for j in sorted(earlier):
                before = parts[j].area
                cut = shapely.union_all(parts[earlier[j]])
                parts[j] = shapely.difference(parts[j], cut)
                overlap += before - parts[j].area
            ok = ~shapely.is_empty(parts)
            p2, i2 = shapely.get_parts(parts[ok], return_index=True)
            p3, i3 = shapely.get_parts(p2, return_index=True)
            sel = (shapely.get_type_id(p3) == 3) & ~shapely.is_empty(p3)
            sel[sel] = shapely.area(p3[sel]) > 0
            parts, prow = p3[sel], prow[ok][i2][i3][sel]
    return parts, prow, overlap


# ---------------------------------------------------------------- boundary from several layers (one per level)
# Analysts often have one file per level (for example 1 region, 7 provinces, 57 districts, 326 subdistricts, each
# file with one name field). The tool joins them itself: the file with the most polygons gives the units.
# When the levels nest, every unit keeps its geometry exactly and takes the name of the bigger unit of each other
# level that holds it. When they cross, the units are cut into the pieces of the overlay of all levels (each piece
# named by every level that holds it) and thin edge slivers are added to a neighbouring piece (see
# overlay_levels). After the join the boundary is one layer with all level fields, as if the user had given it
# like that.
JOINED_SUFFIX = "_boundary_levels"        # <output name>_boundary_levels.gpkg: the joined boundary
JOINED_LAYER = "boundary_levels"
SPLIT_SHARE = 0.999                       # a unit with less of its area in its bigger unit is "split"
MAX_OUTSIDE = 0.10                        # more of the units' area outside every bigger unit: the files do not belong
                                          # together
# Crossing levels: a piece of the overlay is a row of its own when it is real land, i.e. when ANY of these holds:
#   it is the largest piece of its smallest unit or of any name of a bigger level (so every name with area shows);
#   it holds at least SLIVER_SHARE of the area of a unit it belongs to (at any level);
#   it is at least SLIVER_M2 large AND on average at least SLIVER_WIDTH wide (2 x area / perimeter).
# Anything else is an edge sliver (boundary files never match exactly along shared edges) and is added to the
# largest piece of the same smallest unit, or, for land in no smallest unit, to the piece next to it.
SLIVER_SHARE = 0.01
SLIVER_M2 = 10_000.0                      # 1 hectare (2.47 acres)
SLIVER_WIDTH = 10.0                       # metres
GAP_TOL_M2 = 1.0                          # land in a bigger unit but in no smaller unit below this in all: none


def split_paths(text):
    """One answer or flag value -> list of path texts. Accepts one path, several paths separated by comma or
    semicolon (quoted or not), and quoted paths separated by spaces (what Windows drag-and-drop gives)."""
    s = str(text).strip()
    if not s:
        return []
    whole = pc.clean_path(s)
    if os.path.exists(whole):
        return [whole]

    def pieces(t, seps):
        out, cur, quote = [], "", None
        for ch in t:
            if quote:
                cur += ch
                if ch == quote:
                    quote = None
            elif ch in "\"'“”" and not cur.strip():
                quote = "”" if ch == "“" else ch
                cur += ch
            elif ch in seps:
                out.append(cur)
                cur = ""
            else:
                cur += ch
        out.append(cur)
        return [x.strip() for x in out if x.strip()]
    paths = []
    for piece in pieces(s, ",;"):
        p = pc.clean_path(piece)
        if not os.path.exists(p):
            words = [pc.clean_path(w) for w in pieces(piece, " \t")]
            if len(words) > 1 and all(os.path.exists(w) for w in words):
                paths.extend(words)
                continue
        paths.append(p)
    return paths


def as_paths(boundary):
    """The boundary as given (a path, a text with several paths or a list) -> list of Paths."""
    items = boundary if isinstance(boundary, (list, tuple)) else [boundary]
    out = []
    for b in items:
        out.extend(Path(x) for x in (split_paths(b) if isinstance(b, str) else [b]))
    return out


def _filled(col):
    """True where a column has a value (not missing, NaN or blank text); vectorised, no loop in Python."""
    a = np.asarray(col)
    if a.dtype.kind == "f":
        return ~np.isnan(a)
    if a.dtype.kind in "iub":
        return np.ones(len(a), dtype=bool)
    if a.dtype.kind in "US":
        return np.char.strip(a.astype("U")) != ""
    ok = np.array([v is not None for v in a.tolist()], dtype=bool) if len(a) else np.zeros(0, dtype=bool)
    if ok.any():
        txt = np.array([v if isinstance(v, str) else ("x" if not isinstance(v, float) or v == v else "")
                        for v in a[ok].tolist()], dtype=object).astype("U")
        ok[ok] = np.char.strip(txt) != ""
    return ok


def _read_layer(path, layer, geometry=True, what="boundary", dates_as_text=False):
    """Everything of one layer: {'wkb' (None without geometry), 'fields', 'cols', 'crs', 'n'}.
    dates_as_text=True: when a date field stops the read, the date fields are read as text (kept) instead of
    being left out."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                meta, _, wkb, data = pyogrio.raw.read(str(path), layer=layer, read_geometry=geometry)
            except Exception:
                # a date field with a date that does not exist (e.g. year 0) stops the read of the whole table:
                # read the layer again without its date fields (a date is never the name of a unit), or with the
                # dates as text when the date fields are wanted (the field survey)
                info = pyogrio.read_info(str(path), layer=layer)
                keep = [str(f) for f, t in zip(info.get("fields", []), info.get("dtypes", []))
                        if not str(t).startswith("datetime")]
                if len(keep) == len(info.get("fields", [])):
                    raise
                if dates_as_text:
                    meta, _, wkb, data = pyogrio.raw.read(str(path), layer=layer, read_geometry=geometry,
                                                          datetime_as_string=True)
                else:
                    meta, _, wkb, data = pyogrio.raw.read(str(path), layer=layer, read_geometry=geometry,
                                                          columns=keep)
            n = len(wkb) if geometry else (len(data[0]) if len(data) else
                                           int(pyogrio.read_info(str(path), layer=layer).get("features") or 0))
    except Exception as e:
        raise UserError(f"cannot read the {what} file {Path(path).name} ({str(e).splitlines()[0][:200]}). "
                        f"{pc.FORMAT_HINT}")
    fields = [str(x) for x in meta.get("fields", [])]
    crs = meta.get("crs") or ("EPSG:4326" if pc.is_geojson(path) else None)
    return {"wkb": wkb, "fields": fields, "cols": dict(zip(fields, data)),
            "dtypes": dict(zip(fields, (str(t) for t in meta.get("dtypes", [])))), "crs": crs, "n": n}


def _looks_like_report(path, layer, class_field=None):
    """True when the layer has the class field of the report ('predicted' or the chosen one) holding 81 or 82.
    (Only that field is looked at: a code field of a boundary may well hold 81 or 82 as a unit code.)"""
    try:
        info = pyogrio.read_info(str(path), layer=layer)
        want = {"predicted", (class_field or "predicted").casefold()}
        cols = [str(f) for f in info.get("fields", []) if str(f).casefold() in want]
        if not cols:
            return False
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            _, _, _, data = pyogrio.raw.read(str(path), layer=layer, read_geometry=False, columns=cols)
        return any({code_text(v) for v in np.asarray(c, dtype=object)} & {REMAIN, HARVEST} for c in data)
    except Exception:
        return False


def boundary_sources(paths, report=None, class_field=None, layer=None):
    """The files (and folders) given as the boundary -> (sources, skipped). A folder gives the vector files in it
    (not its sub-folders). Left out, with the reason: the report, layers whose class field holds 81 / 82 (when
    there are several files), layers without polygons or features, and a joined boundary written by this tool
    when other files are there.
    source = {'path', 'layer', 'name', 'n'}; skipped = [(name, why)]."""
    rep = Path(report).resolve() if report else None
    files, skipped, made = [], [], []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            inside = sorted((q for q in p.iterdir() if q.is_file() and q.suffix.lower() in pc.VECTOR_EXTS),
                            key=lambda q: q.name.casefold())
            if not inside:
                raise UserError(f"the boundary folder {p} holds no vector files. {pc.FORMAT_HINT}")
            files.extend((q, True) for q in inside)
        elif p.is_file():
            if p.suffix.lower() not in pc.VECTOR_EXTS:
                raise UserError(f"the boundary file {p.name} is not a vector file. {pc.FORMAT_HINT}")
            files.append((p, False))
        else:
            raise UserError(f"boundary file or folder not found: {p}")
    seen, sources = set(), []
    several = len(files) > 1                     # one file given on its own is used as it is (as before)
    for p, in_folder in files:
        key = p.resolve()
        if key in seen:
            continue
        seen.add(key)
        if rep is not None and key == rep:
            skipped.append((p.name, "the harvest report"))
            continue
        try:
            layers = pc.list_layers(p)
        except UserError:
            if in_folder:
                skipped.append((p.name, "not a readable vector layer"))
                continue
            raise
        many = len(layers) > 1                   # read a layer by its name only when the file has several
        if layer is not None:
            if layer not in [x[0] for x in layers]:
                raise UserError(f"the boundary file {p.name} has no layer '{layer}'; its layers: "
                                + ", ".join(x[0] for x in layers))
            layers = [x for x in layers if x[0] == layer]
        polys = pc.polygon_layers(layers)
        if not polys:
            skipped.append((p.name, "no polygons"))
            continue
        for name, _, n in polys:
            lay = name if many else None
            label = p.name + (f" (layer {name})" if lay else "")
            if not n:
                skipped.append((label, "no features"))
            elif several and _looks_like_report(p, lay, class_field):
                skipped.append((label, "holds the classes 81 / 82: a harvest report"))
            elif p.stem.endswith((JOINED_SUFFIX, JOINED_SUFFIX + ".tmp")) and p.suffix.lower() == ".gpkg":
                made.append({"path": p, "layer": lay, "name": label, "n": n})
            else:
                sources.append({"path": p, "layer": lay, "name": label, "n": n})
    if sources:
        skipped.extend((s["name"], "made by this tool in an earlier run (the joined levels)") for s in made)
    else:
        sources = made
    if not sources:
        why = "; ".join(f"{n}: {w}" for n, w in skipped)
        raise UserError("no boundary layer was found in what was given" + (f" ({why})" if why else ""))
    return sources, skipped


def split_stacked(src, fields=None):
    """A layer made of several layers stacked one under the other (each polygon has a value in only one of the
    level fields) -> one source per level, or None when the layer is not like that. fields = the level fields
    when the user gave them; else every field that is filled in some polygons and empty in others is looked at."""
    n = src["n"]
    filled = {f: _filled(src["cols"][f]) for f in src["fields"]}
    if fields:
        if any(f not in filled for f in fields):
            return None
        cand = list(fields)
    else:
        cand = [f for f in src["fields"] if 0 < filled[f].sum() < n]
    if len(cand) < 2 or n < 2 or len(cand) > 60:
        return None
    pattern = np.zeros(n, dtype=np.int64)
    for j, f in enumerate(cand):
        pattern |= filled[f].astype(np.int64) << j
    groups = np.unique(pattern)
    if len(groups) < 2 or (groups == 0).any():
        return None
    if fields and any(bin(int(g)).count("1") != 1 for g in groups):
        return None
    used = 0
    for g in groups:                                  # the groups must not share a field
        if used & int(g):
            return None
        used |= int(g)
    out = []
    for g in groups:
        rows = np.flatnonzero(pattern == g)
        gf = [f for j, f in enumerate(cand) if int(g) >> j & 1]
        out.append(dict(src, rows=rows, fields=gf, n=len(rows), name=f"{src['name']} ({', '.join(gf)})",
                        stacked=True))
    return out


def _rows(src, values):
    return values if src.get("rows") is None else values[src["rows"]]


def _name_tokens(src):
    p = src["path"]
    text = " ".join(x for x in (p.stem, src.get("layer") or "") if x)
    return {t.casefold() for t in re.split(r"[\W_]+", text) if t}


def pick_field(src):
    """The field that holds the unit names, when it is clear: the only field with values; else the field named
    like a word of the file (or layer, or folder) name; else the only text field whose values are all different.
    None when it is not clear."""
    fields = [f for f in src["fields"] if _filled(_rows(src, src["cols"][f])).any()]
    if len(fields) == 1:
        return fields[0]
    for words in (_name_tokens(src), {t.casefold() for t in re.split(r"[\W_]+", src["path"].parent.name) if t}):
        hit = [f for f in fields if f.casefold() in words]
        if len(hit) == 1:
            return hit[0]
    text = []
    for f in fields:
        vals = [norm_value(v) for v in _rows(src, src["cols"][f])]
        if all(isinstance(v, str) and v.strip() for v in vals) and \
                len({v.strip().casefold() for v in vals}) == len(vals):
            text.append(f)
    return text[0] if len(text) == 1 else None


def source_fields(src):
    """[(field, distinct values, two examples)] of a source, like layer_fields."""
    out = []
    for f in src["fields"]:
        vals = [norm_value(v) for v in _rows(src, src["cols"][f])]
        distinct = sorted({v for v in vals if v is not None}, key=natural_key)
        out.append((f, len(distinct) + (1 if any(v is None for v in vals) else 0), distinct[:2]))
    return out


def _differing_parts(texts):
    """The part of each text that differs from the others (common first and last words removed)."""
    words = [[w for w in re.split(r"[\W_]+", t) if w] for t in texts]
    if not all(words):
        return [""] * len(texts)
    a = 0
    while all(len(w) > a for w in words) and len({w[a].casefold() for w in words}) == 1:
        a += 1
    b = 0
    while all(len(w) - a > b for w in words) and len({w[len(w) - 1 - b].casefold() for w in words}) == 1:
        b += 1
    return [" ".join(w[a:len(w) - b]) for w in words]


def level_names(levels):
    """Column names of the levels: the field names; when two levels use the same field name (e.g. all 'name'),
    the part of the file (or layer) names that differs."""
    names = [s["field"] for s in levels]
    groups = {}
    for i, n in enumerate(names):
        groups.setdefault(n.casefold(), []).append(i)
    for idx in groups.values():
        if len(idx) < 2:
            continue
        for texts in ([levels[i].get("layer") or levels[i]["path"].stem for i in idx],
                      [levels[i]["path"].parent.name for i in idx]):
            parts = _differing_parts(texts)
            if all(parts) and len({x.casefold() for x in parts}) == len(parts):
                for i, x in zip(idx, parts):
                    names[i] = clean_text(x, 60)
                break
    return unique_headers(names)


def _project_clean(src, crs, workers):
    """Polygons of a source in `crs` (repaired, one polygon per part) and the source row of each."""
    g, _ = pc.from_wkb_safe(_rows(src, src["wkb"]))
    keep = ~shapely.is_missing(g)
    keep[keep] = ~shapely.is_empty(g[keep])
    if keep.any() and pyproj.CRS(src["crs"]) != pyproj.CRS(crs):
        g = g.copy()
        g[keep] = pc.project_geoms(g[keep], src["crs"], crs, workers)
    return pc.clean_polygons(g, workers, {})


def _safe_areas(a, b):
    """Area of a[i] & b[i] for every pair; a pair GEOS cannot intersect is tried again after a repair."""
    try:
        return shapely.area(shapely.intersection(a, b))
    except Exception:
        out = np.zeros(len(a))
        for k in range(len(a)):
            try:
                out[k] = shapely.intersection(a[k], b[k]).area
            except Exception:
                out[k] = shapely.intersection(shapely.make_valid(shapely.set_precision(a[k], 1e-6)),
                                              shapely.make_valid(shapely.set_precision(b[k], 1e-6))).area
        return out


def parent_shares(small, big, workers=1, group=None):
    """For every unit of `small` (prepared by _geoms): the unit of `big` holding the largest share of its area.
    Returns dict(area, best (-1 = none), best_area, covered (area inside any unit of big), n_parents).
    group = the unit (name) of every row of big: rows with the same name count as one unit (a unit may be stored
    as several polygons); best is then a group number.
    The pairs are found with an STRtree; a part lying wholly inside a bigger unit needs no intersection; the
    rest are intersected. All of it runs in threads over chunks of the small parts (boundary polygons can have
    thousands of vertices each, so the costly parts are spread over the chunks)."""
    sp, srow, n_s = small["parts"], small["prow"], small["n"]
    bp, brow, n_b = big["parts"], big["prow"], big["n"]
    if group is not None:
        brow, n_b = np.asarray(group, dtype=np.int64)[brow], int(np.max(group)) + 1 if len(group) else 0
    s_area = shapely.area(sp) if len(sp) else np.zeros(0)
    area = np.bincount(srow, weights=s_area, minlength=n_s) if len(sp) else np.zeros(n_s)
    best = np.full(n_s, -1, dtype=np.int64)
    best_area, covered, n_par = np.zeros(n_s), np.zeros(n_s), np.zeros(n_s, dtype=np.int64)
    if not len(sp) or not len(bp):
        return dict(area=area, best=best, best_area=best_area, covered=covered, n_parents=n_par)
    tree = STRtree(bp)          # (no shapely.prepare here: a prepared geometry must not be used by two threads)

    def one(ix):
        si, bi = tree.query(sp[ix], predicate="intersects")
        si = ix[si]
        whole = shapely.contains(bp[bi], sp[si])
        a = np.where(whole, s_area[si], 0.0)
        rest = np.flatnonzero(~whole)
        if len(rest):
            a[rest] = _safe_areas(sp[si[rest]], bp[bi[rest]])
        return si, bi, a
    w = max(1, min(workers, len(sp)))
    order = np.argsort(-shapely.get_num_coordinates(sp), kind="stable")
    chunks = [np.sort(order[k::w * 4]) for k in range(min(len(sp), w * 4))]
    if w == 1:
        got = [one(np.arange(len(sp)))]
    else:
        with ThreadPoolExecutor(w) as ex:
            got = list(ex.map(one, chunks))
    si = np.concatenate([g[0] for g in got])
    bi = np.concatenate([g[1] for g in got])
    a = np.concatenate([g[2] for g in got])
    key = srow[si].astype(np.int64) * n_b + brow[bi]
    uk, inv = np.unique(key, return_inverse=True)
    s = np.bincount(inv, weights=a)
    ok = s > pc.NOISE_M2
    uk, s = uk[ok], s[ok]
    r, b = uk // n_b, uk % n_b
    np.add.at(covered, r, s)
    np.add.at(n_par, r, 1)
    order = np.lexsort((-s, r))
    first = order[np.r_[True, r[order][1:] != r[order][:-1]]] if len(order) else order
    best[r[first]] = b[first]
    best_area[r[first]] = s[first]
    return dict(area=area, best=best, best_area=best_area, covered=covered, n_parents=n_par)


def _work_crs(sources):
    """A metre CRS for comparing the layers before the area projection is known: the UTM zone of the data."""
    for s in sources:
        g, _ = pc.from_wkb_safe(_rows(s, s["wkb"]))
        g = g[~shapely.is_missing(g)]
        if len(g) and s["crs"]:
            return pc.resolve_area_crs(None, s["crs"], tuple(shapely.total_bounds(g)), warn=False)
    raise UserError("the boundary files have no polygons with a coordinate system")


def _geoms(plan, i, crs, workers):
    lv = plan["levels"][i]
    cache = lv.setdefault("_geoms", {})
    k = crs_text(pyproj.CRS(crs))
    if k not in cache:
        parts, prow = _project_clean(lv, crs, workers)
        cache.clear()
        cache[k] = {"parts": parts, "prow": prow, "n": lv["n"]}
    return cache[k]


def name_groups(src):
    """(group number of every row, the name of every group): rows with the same name are one unit."""
    names = [norm_value(v) for v in _rows(src, src["cols"][src["field"]])]
    seen = {}
    grp = np.array([seen.setdefault(v, len(seen)) for v in names], dtype=np.int64)
    return grp, list(seen)


def _contains_score(plan, big, small, crs, workers):
    key = (big, small, crs_text(pyproj.CRS(crs)))
    cache = plan.setdefault("_scores", {})
    if key in cache:
        return cache[key]
    sh = parent_shares(_geoms(plan, small, crs, workers), _geoms(plan, big, crs, workers), workers,
                       name_groups(plan["levels"][big])[0])
    tot = sh["area"].sum()
    cache[key] = sh["best_area"].sum() / tot if tot > 0 else 0.0
    return cache[key]


def _own_title(lv):
    """A title the user typed (None when it is only the field name again)."""
    t = clean_text(lv.get("title") or "", 250)
    return t if t and t != lv["field"] else None


def plan_boundary(paths, report=None, class_field=None, levels=None, layer=None, workers=1, ask_field=None,
                  fallback_crs=None):
    """Work out the levels of a boundary given as several files, a folder or one stacked file.

    levels = None (automatic), or the user's choice: [{'field', 'title'}] (flags: matched to the files by field
    name, else one per file in the order given) or [{'file', 'layer', 'field', 'title'}] (question mode).
    Returns None when the boundary is one ordinary layer (all level fields in every polygon); else the plan:
    {'levels': [source with 'field', 'name', 'title'] from the largest unit inwards, 'skipped', 'stacked',
    'given', 'notes'}. ask_field(source) asks for the name field when it is not clear (question mode).
    fallback_crs = the coordinate system taken when no boundary file has one (the report's)."""
    paths = [Path(p) for p in paths]
    sources, skipped = boundary_sources(paths, report, class_field, layer)
    notes = []
    for s in sources:                                 # one file: the attributes tell first whether it is stacked
        s.update(_read_layer(s["path"], s["layer"], geometry=len(sources) > 1))
    stacked = False
    full = bool(levels) and all(lv.get("file") for lv in levels)
    if len(sources) == 1:
        one = sources[0]
        fields = [lv["field"] for lv in levels] if levels and not full else None
        parts = split_stacked(one, fields)
        if parts is None:
            if full:
                raise UserError(f"the boundary file {one['name']} cannot be split into its levels any more; "
                                f"answer the questions again")
            return None
        one.update(_read_layer(one["path"], one["layer"]))
        parts = split_stacked(one, fields)
        sources, stacked = parts, True
        notes.append(f"boundary: {one['name']} holds {len(parts)} layers stacked one under the other (each polygon "
                     f"has a value in only one of the fields {', '.join(f for s in parts for f in s['fields'])}); "
                     f"it is split into one layer per level and joined.")
    missing = [s["name"] for s in sources if not s["crs"]]
    if missing:
        known = {pyproj.CRS(s["crs"]) for s in sources if s["crs"]}
        if not known and fallback_crs:
            known = {pyproj.CRS(fallback_crs)}
        if len(known) != 1:
            raise UserError(f"the boundary file {missing[0]} has no coordinate system (.prj missing). Save it again "
                            f"with its real coordinate system.")
        c = next(iter(known))
        for s in sources:
            if not s["crs"]:
                s["crs"] = crs_text(c)
        notes.append(f"boundary: {', '.join(missing)} {'has' if len(missing) == 1 else 'have'} no coordinate system; "
                     f"taken to be {pc.crs_label(c)} like the other files.")
    given = bool(levels)
    if full:                                          # question mode: file, layer and field of every level
        chosen = []
        for lv in levels:
            hit = [s for s in sources if s["path"].resolve() == Path(lv["file"]).resolve()
                   and (s.get("layer") or None) == (lv.get("layer") or None)
                   and (not s.get("stacked") or lv["field"] in s["fields"])]
            if not hit or lv["field"] not in hit[0]["fields"]:
                raise UserError(f"the boundary file {Path(lv['file']).name} has no field '{lv['field']}' any more; "
                                f"answer the questions again")
            chosen.append(dict(hit[0], field=lv["field"], title=_own_title(lv)))
        used = {id(s) for s in sources if any(s["path"] == c["path"] and s.get("layer") == c.get("layer")
                                              and s["fields"] == c["fields"] for c in chosen)}
        skipped.extend((s["name"], "left out by you") for s in sources if id(s) not in used)
    elif given and stacked:
        chosen = [dict(s, field=s["fields"][0], title=_own_title(lv))
                  for lv in levels for s in sources if s["fields"] == [lv["field"]]]
    elif given:
        fields = [lv["field"] for lv in levels]
        holders = [[s for s in sources if f in s["fields"]] or
                   [s for s in sources if f.casefold() in {x.casefold() for x in s["fields"]}] for f in fields]
        if all(len(h) == 1 for h in holders) and len({id(h[0]) for h in holders}) == len(fields):
            chosen = []
            for lv, h in zip(levels, holders):
                f = lv["field"] if lv["field"] in h[0]["fields"] else \
                    [x for x in h[0]["fields"] if x.casefold() == lv["field"].casefold()][0]
                chosen.append(dict(h[0], field=f, title=_own_title(lv)))
            skipped.extend((s["name"], "none of the --levels fields") for s in sources
                           if all(s is not h[0] for h in holders))
        elif len(fields) == len(sources):             # one field per file, in the order the files are given
            chosen = []
            for lv, s in zip(levels, sources):
                low = [x for x in s["fields"] if x.casefold() == lv["field"].casefold()]
                f = lv["field"] if lv["field"] in s["fields"] else (low[0] if len(low) == 1 else None)
                if f is None:
                    raise UserError(f"the boundary file {s['name']} has no field '{lv['field']}'; its fields: "
                                    + (", ".join(s["fields"]) or "none") + ". Give one field per boundary file in "
                                    "--levels, in the order of the files.")
                chosen.append(dict(s, field=f, title=_own_title(lv)))
        else:
            raise UserError(f"--levels has {pc.plural(len(fields), 'field')} for "
                            f"{pc.plural(len(sources), 'boundary file')}"
                            f" ({', '.join(s['name'] for s in sources)}). Give one field per file, in the order of "
                            f"the files, or leave --levels out to let the tool find them.")
    else:
        chosen, unclear = [], []
        for s in sources:
            f = pick_field(s)
            if f is None:
                if not any(_filled(_rows(s, s["cols"][x])).any() for x in s["fields"]):
                    raise UserError(f"the boundary file {s['name']} has no field with unit names (no attribute "
                                    f"values)")
                if ask_field is None:
                    unclear.append(s)
                    continue
                f = ask_field(s)
            chosen.append(dict(s, field=f, title=None))
        if unclear:
            raise UserError(
                "cannot tell which field holds the unit names in " + "; ".join(
                    f"{s['name']} (fields: {', '.join(s['fields'])})" for s in unclear)
                + ". Give one field per boundary file with --levels, in the order of the files "
                  "(or run without arguments: the tool then asks).")
    if not chosen:
        raise UserError("no level was chosen")
    if len(chosen) == 1:
        raise UserError(f"only one boundary layer is left ({chosen[0]['name']}); give it as the boundary on its "
                        f"own, with its level fields")
    plan = {"levels": chosen, "skipped": skipped, "stacked": stacked, "given": given, "notes": notes}
    crs = _work_crs(chosen)
    plan["work_crs"] = crs
    counts = [s["n"] for s in chosen]
    if not given:
        # fewest polygons = largest level. When two levels have nearly as many polygons (less than twice), the
        # count can mislead (a unit may be drawn as several polygons), so containment decides: the level whose
        # units hold the other's units more completely is the larger one.
        idx = sorted(range(len(chosen)), key=lambda i: (counts[i], i))
        moved = True
        while moved:
            moved = False
            for k in range(len(idx) - 1):
                i, j = idx[k], idx[k + 1]
                if counts[j] < 2 * counts[i] and \
                        _contains_score(plan, j, i, crs, workers) > _contains_score(plan, i, j, crs, workers) + 1e-6:
                    idx[k], idx[k + 1] = j, i
                    moved = True
        plan["levels"] = [chosen[i] for i in idx]
        plan.pop("_scores", None)                     # (its keys were positions in the old order)
    elif any(a > b for a, b in zip(counts, counts[1:])):
        notes.append("boundary: the levels are used in the order you gave (" + " > ".join(
            f"{s['field']} ({c:,})" for s, c in zip(chosen, counts)) + "), although a level above has more "
            "polygons than a level below it. Usually the largest units come first and have the fewest polygons.")
    names = level_names(plan["levels"])
    for lv, n in zip(plan["levels"], names):
        lv["level"] = n
    if stacked and not given:
        # found from the attributes alone: fields filled in some rows and empty in others may also be notes of an
        # ordinary layer. Stacked levels must lie inside each other; if they do not, the file is one ordinary layer.
        try:
            join_levels(plan, crs, workers)
        except UserError:
            return None
    return plan


_JOIN_MEMO = {}          # the last join of boundary levels: {'key', 'values', 'facts'}


def join_levels(plan, area_crs, workers=1):
    """Join the levels (areas in area_crs). Nested levels: every unit of the smallest level takes the name of the
    unit of each bigger level that holds the largest share of its area; plan['values'] = one list per level, rows
    of the smallest layer, and plan['pieces'] = None. Crossing levels (a unit cut by a bigger level's line
    beyond sliver size) or land of a bigger level in no smallest unit: plan['pieces'] = the pieces of the overlay
    of all levels (overlay_levels). Also fills plan['facts'] and plan['cut']; UserError when the layers do not
    belong together."""
    k = crs_text(pyproj.CRS(area_crs))
    if plan.get("joined_crs") == k:
        return plan
    lv = plan["levels"]
    # question mode joins once for the summary; the run that follows builds the plan again from the same files:
    # the result of the last join is kept, so the same files, fields and projection are not joined twice
    memo_key = (k, json.dumps([[file_sig(x["path"]), str(Path(x["path"]).resolve()), x.get("layer"), x["field"],
                                None if x.get("rows") is None else
                                hashlib.sha1(np.ascontiguousarray(np.asarray(x["rows"])).tobytes()).hexdigest()]
                               for x in lv], sort_keys=True, default=str))
    if _JOIN_MEMO.get("key") == memo_key:
        plan.update(values=[list(v) for v in _JOIN_MEMO["values"]], facts=[dict(f) for f in _JOIN_MEMO["facts"]],
                    pieces=_JOIN_MEMO["pieces"], cut=_JOIN_MEMO["cut"], joined_crs=k)
        return plan
    last = len(lv) - 1
    small = _geoms(plan, last, area_crs, workers)
    s_box = shapely.box(*shapely.total_bounds(small["parts"])) if len(small["parts"]) else None
    values, facts, gap_maybe = [], [], False
    for i in range(last):
        big = _geoms(plan, i, area_crs, workers)
        b_box = shapely.box(*shapely.total_bounds(big["parts"])) if len(big["parts"]) else None
        if s_box is None or b_box is None or not s_box.intersects(b_box):
            raise UserError(
                f"the boundary files do not belong together: {lv[last]['name']} ({lv[last]['level']}) and "
                f"{lv[i]['name']} ({lv[i]['level']}) do not cover the same place. Check that all the files are of "
                f"the same area and that each has its real coordinate system.")
        grp, gnames = name_groups(lv[i])
        sh = parent_shares(small, big, workers, grp)
        tot = sh["area"].sum()
        outside = float(np.clip(sh["area"] - sh["covered"], 0, None).sum())
        if tot > 0 and outside / tot > MAX_OUTSIDE:
            raise UserError(
                f"the boundary files do not belong together: {100 * outside / tot:.0f} % of the area of the "
                f"{lv[last]['level']} units ({lv[last]['name']}) lies outside every {lv[i]['level']} unit "
                f"({lv[i]['name']}). Check that the files are of the same area and the same date, and that each "
                f"has its real coordinate system.")
        val = [gnames[b] if b >= 0 else None for b in sh["best"]]
        has = sh["area"] > 0
        share = np.divide(sh["best_area"], sh["area"], out=np.zeros(len(has)), where=has)
        facts.append({"level": lv[i]["level"], "split": int((has & (sh["best"] >= 0) & (share < SPLIT_SHARE)
                                                               & (sh["n_parents"] >= 2)).sum()),
                      "part_out": int((has & (sh["best"] >= 0) & (share < SPLIT_SHARE) & (sh["n_parents"] == 1)).sum()),
                      "none": int((has & (sh["best"] < 0)).sum()), "outside": outside / tot if tot else 0.0})
        values.append(val)
        # land of this level in no smallest unit? (bigger units that overlap each other only make this test say
        # yes too often; the overlay then finds no such land)
        gap_maybe |= float(shapely.area(big["parts"]).sum()) - float(sh["covered"].sum()) > GAP_TOL_M2
    values.append([norm_value(v) for v in _rows(lv[last], lv[last]["cols"][lv[last]["field"]])])
    pieces, cut = None, None
    if gap_maybe or any(f["split"] or f["part_out"] for f in facts):
        pc.tick("cutting the boundary units along the lines of the bigger units")
        pieces, cut, cut_facts = overlay_levels(plan, area_crs, workers)
        if pieces is not None:
            for f, c in zip(facts, cut_facts):
                f.update(c)
    plan.update(values=values, facts=facts, pieces=pieces, cut=cut, joined_crs=k)
    _JOIN_MEMO.update(key=memo_key, values=[list(v) for v in values], facts=[dict(f) for f in facts],
                      pieces=pieces, cut=cut)
    return plan


def _polygons_of(g, src):
    """The polygon parts of geometries g (results of overlay operations: may be multi-part, collections with
    lines, or empty) and, for each part, src of the geometry it came from."""
    p, i = shapely.get_parts(g, return_index=True)
    p2, i2 = shapely.get_parts(p, return_index=True)
    ok = (shapely.get_type_id(p2) == 3) & ~shapely.is_empty(p2)
    ok[ok] = shapely.area(p2[ok]) > 0
    return p2[ok], np.asarray(src)[i[i2[ok]]]


def _cut_by(pieces, bparts, workers):
    """Cut every piece along the polygons of one level. Returns (polygons, piece of each, part of the level
    holding it or -1 for the rest of a piece outside every part). Polygons of the level that overlap: the first
    in file order keeps the shared part (as for the boundary layer)."""
    if not len(pieces):
        return pieces, np.zeros(0, np.int64), np.zeros(0, np.int64)
    if not len(bparts):
        return pieces, np.arange(len(pieces)), np.full(len(pieces), -1, np.int64)
    pi, bi = STRtree(bparts).query(pieces, predicate="intersects")
    o = np.lexsort((bi, pi))
    pi, bi = pi[o], bi[o]
    first = np.r_[True, pi[1:] != pi[:-1]] if len(pi) else np.zeros(0, bool)
    # a piece whose first part (in file order) holds all of it is not cut at all
    whole = np.zeros(len(pi), bool)
    whole[first] = shapely.contains(bparts[bi[first]], pieces[pi[first]])
    owner = np.full(len(pieces), -1, np.int64)
    owner[pi[whole]] = bi[whole]
    done = np.zeros(len(pieces), bool)
    done[pi[whole]] = True
    hits = {}
    for a, b in zip(pi[~done[pi]], bi[~done[pi]]):
        hits.setdefault(int(a), []).append(int(b))
    todo = sorted(hits, key=lambda a: -shapely.get_num_coordinates(pieces[a]))

    def one(a):
        rest, out = pieces[a], []
        for b in hits[a]:
            try:
                out.append((shapely.intersection(rest, bparts[b]), b))
                rest = shapely.difference(rest, bparts[b])
            except shapely.errors.GEOSException:          # a shape GEOS cannot cut: snapped to a micrometre grid
                r2 = shapely.make_valid(shapely.set_precision(rest, 1e-6))
                b2 = shapely.make_valid(shapely.set_precision(bparts[b], 1e-6))
                out.append((shapely.intersection(r2, b2), b))
                rest = shapely.difference(r2, b2)
        out.append((rest, -1))
        return a, out
    with ThreadPoolExecutor(max(1, min(workers, len(todo) or 1))) as ex:
        got = list(ex.map(one, todo))
    keep = ~np.isin(np.arange(len(pieces)), list(hits))         # whole pieces and pieces touching no part
    geoms, src, part = [pieces[keep]], [np.flatnonzero(keep)], [owner[keep]]
    for a, out in got:
        g = np.array([x[0] for x in out], dtype=object)
        p, s = _polygons_of(g, np.arange(len(out)))
        geoms.append(p)
        src.append(np.full(len(p), a, np.int64))
        part.append(np.array([out[k][1] for k in s], dtype=np.int64))
    return np.concatenate(geoms), np.concatenate(src), np.concatenate(part)


def overlay_levels(plan, area_crs, workers=1):
    """The pieces of the overlay of all levels (in area_crs): every smallest unit is cut along the lines of the
    units of every bigger level, and land of a bigger unit that lies in no smallest unit is a piece too. Every
    piece is named by each level that holds it (None for a level that does not). Edge slivers are added to a
    neighbouring piece (rule at SLIVER_SHARE). Returns (pieces, cut, per-level facts), or (None, None, None)
    when nothing is cut and there is no such land: then the plain join (one name per unit) is exact.
    pieces = {'wkb', 'crs', 'values'} (one feature per piece; values: one list per level); cut = numbers for
    the messages; facts per level: units split between two or more of its units / partly outside all of them /
    in none."""
    lv = plan["levels"]
    last = len(lv) - 1
    groups = [name_groups(x) for x in lv]
    small = _geoms(plan, last, area_crs, workers)
    P = small["parts"]
    unit = small["prow"].astype(np.int64)
    lab = np.full((len(P), last + 1), -1, dtype=np.int64)
    lab[:, last] = groups[last][0][unit]
    for i in range(last - 1, -1, -1):
        big = _geoms(plan, i, area_crs, workers)
        bp = big["parts"]
        bg = groups[i][0][big["prow"]]
        if len(bp):
            # land of this level in no piece so far: one more piece, without a smallest unit
            gap = shapely.difference(shapely.union_all(bp), shapely.union_all(P)) if len(P) else shapely.union_all(bp)
            gp, _ = _polygons_of(np.array([gap], dtype=object), [0])
            gp = gp[shapely.area(gp) > pc.NOISE_M2]
            if len(gp):
                P = np.concatenate([P, gp])
                unit = np.concatenate([unit, np.full(len(gp), -1, np.int64)])
                lab = np.vstack([lab, np.full((len(gp), last + 1), -1, np.int64)])
        P, src, part = _cut_by(P, bp, workers)
        unit, lab = unit[src], lab[src]
        lab[:, i] = np.where(part >= 0, bg[np.maximum(part, 0)], -1)
    gap = unit < 0

    # ---- edge slivers
    area = shapely.area(P)
    perim = shapely.length(P)
    gid_col = np.where(gap, np.arange(len(P)), -1)               # land in no smallest unit: every polygon alone
    rows = np.column_stack([unit, gid_col, lab])
    _, grp = np.unique(rows, axis=0, return_inverse=True)
    grp = grp.ravel()
    n_g = int(grp.max()) + 1 if len(grp) else 0
    g_area = np.bincount(grp, weights=area, minlength=n_g)
    g_per = np.bincount(grp, weights=perim, minlength=n_g)
    g_first = np.full(n_g, len(P), np.int64)
    np.minimum.at(g_first, grp, np.arange(len(P)))
    g_unit, g_lab = unit[g_first], lab[g_first]
    keep = (g_area >= SLIVER_M2) & (2 * g_area >= SLIVER_WIDTH * g_per)
    for j in range(last + 1):
        has = g_lab[:, j] >= 0
        if not has.any():
            continue
        n_j = int(g_lab[has, j].max()) + 1
        tot = np.bincount(g_lab[has, j], weights=g_area[has], minlength=n_j)
        keep[has] |= g_area[has] >= SLIVER_SHARE * tot[g_lab[has, j]]
        o = np.flatnonzero(has)[np.lexsort((-g_area[has], g_lab[has, j]))]
        keep[o[np.r_[True, g_lab[o[1:], j] != g_lab[o[:-1], j]]]] = True     # the largest piece of every name
    o = np.flatnonzero(g_unit >= 0)
    o = o[np.lexsort((-g_area[o], g_unit[o]))]
    f = o[np.r_[True, g_unit[o[1:]] != g_unit[o[:-1]]]] if len(o) else o
    largest_of_unit = np.full(small["n"], -1, np.int64)
    largest_of_unit[g_unit[f]] = f
    keep[f] = True
    target = np.arange(n_g)
    sl = ~keep & (g_unit >= 0)
    target[sl] = largest_of_unit[g_unit[sl]]
    # a sliver of land in no smallest unit goes to the piece next to it that shares the longest edge with it
    # (one with the same names at the levels that hold the sliver first)
    gs = np.flatnonzero(~keep & (g_unit < 0))
    if len(gs):
        is_gs = np.zeros(n_g, bool)
        is_gs[gs] = True
        pk = np.flatnonzero(~is_gs[grp])                         # polygons a sliver may join
        if len(pk):
            tree = STRtree(P[pk])
            gpoly = P[g_first[gs]]
            near = shapely.buffer(gpoly, 1.0)
            a, b = tree.query(near, predicate="intersects")
            if len(a):
                shared = shapely.area(shapely.intersection(near[a], P[pk[b]]))
                cand = target[grp[pk[b]]]
                same = ((g_lab[cand] == g_lab[gs[a]]) | (g_lab[gs[a]] < 0)).all(axis=1)
                o = np.lexsort((-shared, ~same, a))
                f = o[np.r_[True, a[o][1:] != a[o][:-1]]]
                target[gs[a[f]]] = cand[f]
            alone = np.setdiff1d(np.arange(len(gs)), a)              # touching nothing: the nearest piece
            if len(alone):
                ia, ib = tree.query_nearest(gpoly[alone])
                _, f = np.unique(ia, return_index=True)
                target[gs[alone[ia[f]]]] = target[grp[pk[ib[f]]]]
        else:
            keep[gs] = True
    n_sliver = int((target != np.arange(n_g)).sum())
    sliver_m2 = float(g_area[target != np.arange(n_g)].sum())
    final = target[grp]
    f_unit, f_lab = g_unit[final], g_lab[final]

    names = [groups[j][1] for j in range(last + 1)]
    fkeys = [tuple(names[j][x] if x >= 0 else None for j, x in enumerate(r)) for r in f_lab]
    per_unit = {}
    for u, key in zip(f_unit, fkeys):
        if u >= 0:
            per_unit.setdefault(int(u), set()).add(key)
    if all(len(s) == 1 for s in per_unit.values()) and not (f_unit < 0).any():
        # nested: every unit keeps one name and no land outside the units makes a row of its own; slivers alone
        # (for example a top level drawn a little wider than the units) change nothing, so the plain join is used
        return None, None, None

    # ---- one feature per smallest unit and name combination (land in no smallest unit: per combination)
    feat = {}
    for k, (u, key) in enumerate(zip(f_unit, fkeys)):
        feat.setdefault((int(u) if u >= 0 else small["n"], key), []).append(k)
    order = sorted(feat, key=lambda x: (x[0], min(feat[x])))
    groups_ix = [feat[x] for x in order]

    def dissolve(ix):
        return P[ix[0]] if len(ix) == 1 else shapely.union_all(P[ix])
    with ThreadPoolExecutor(max(1, min(workers, len(groups_ix)))) as ex:
        geoms = list(ex.map(dissolve, groups_ix))
    values = [[x[1][j] for x in order] for j in range(last + 1)]
    pieces = {"wkb": shapely.to_wkb(np.array(geoms, dtype=object)), "crs": crs_text(pyproj.CRS(area_crs)),
              "values": values}
    total = float(area.sum())
    keys = {x[1] for x in order}
    gap_keys = {x[1] for x in order if x[0] >= small["n"]}
    kept_gap_m2 = float(sum(area[k] for x in order if x[0] >= small["n"] for k in feat[x]))
    cut = {"rows": len(keys), "gap_rows": len(gap_keys), "gap_share": kept_gap_m2 / total if total else 0.0,
           "slivers": n_sliver, "sliver_share": sliver_m2 / total if total else 0.0,
           "units_cut": sum(len(s) > 1 for s in per_unit.values())}
    facts = []
    for j in range(last):
        named = {}
        for u, key in zip(f_unit, fkeys):
            if u >= 0:
                named.setdefault(int(u), set()).add(key[j])
        facts.append({"split": sum(len(s - {None}) >= 2 for s in named.values()),
                      "part_out": sum(None in s and len(s) >= 2 for s in named.values()),
                      "none": sum(s == {None} for s in named.values())})
    return pieces, cut, facts


def _share_text(x):
    """A share of the area as plain text: '0.42 %', 'less than 0.01 %'."""
    return f"{100 * x:.2f} %" if x >= 0.0001 else "less than 0.01 %"


def join_lines(plan):
    """Plain sentences on how well the units fit into the bigger units (for the summary and the NOTE)."""
    lv = plan["levels"]
    small = lv[-1]["level"]
    cut = plan.get("cut")
    out = []
    for f in plan["facts"]:
        if cut:                                           # crossing levels: the units were cut into pieces
            if f["split"]:
                out.append(f"{pc.plural(f['split'], small + ' unit')} lie in two or more {f['level']} units: they "
                           f"are cut along the {f['level']} boundary, so the table has one row per {small} and "
                           f"{f['level']} piece ({pc.plural(cut['rows'], 'row')}) and every name appears.")
            if f["part_out"]:
                out.append(f"{pc.plural(f['part_out'], small + ' unit')} lie partly outside every {f['level']} "
                           f"unit: the part outside is a row of its own, shown as '{NO_VALUE}' under "
                           f"{f['level']}.")
        else:
            if f["split"]:
                out.append(f"{pc.plural(f['split'], small + ' unit')} of {lv[-1]['n']:,} reach into a second "
                           f"{f['level']} unit only with thin edge slivers; each takes the name of the "
                           f"{f['level']} unit that holds it.")
            if f["part_out"]:
                out.append(f"{pc.plural(f['part_out'], small + ' unit')} lie partly outside every {f['level']} "
                           f"unit (less than 99.9 % inside); each takes the name of the unit it touches.")
        if f["none"]:
            out.append(f"{pc.plural(f['none'], small + ' unit')} lie in no {f['level']} unit; shown as "
                       f"'{NO_VALUE}'.")
    if cut and cut["gap_rows"]:
        out.append(f"{pc.plural(cut['gap_rows'], 'piece')} of land inside the boundary lie in no {small} unit "
                   f"({_share_text(cut['gap_share'])} of the area): each is a row of its own, named by the levels "
                   f"that hold it ('{NO_VALUE}' for the others), so its crop is not counted as outside.")
    if cut and cut["slivers"]:
        out.append(f"Thin edge slivers where the boundary files do not match exactly "
                   f"({pc.plural(cut['slivers'], 'piece')}, {_share_text(cut['sliver_share'])} of the area) are "
                   f"added to the piece next to them: they make no rows of their own, and their crop still counts.")
    if not out:
        out.append("Every unit lies inside one bigger unit.")
    return out


def plan_summary(plan):
    """The lines shown before the run: levels, files used, files skipped, how well the units fit."""
    lv = plan["levels"]
    lines = ["Levels found: " + " > ".join(f"{x.get('title') or x['level']} ({pc.plural(x['n'], 'polygon')})"
                                          if i == 0 else f"{x.get('title') or x['level']} ({x['n']:,})"
                                          for i, x in enumerate(lv))]
    lines.append("Files used: " + "; ".join(f"{x['name']} (field {x['field']})" for x in lv))
    if plan["skipped"]:
        lines.append("Skipped: " + "; ".join(f"{n} ({why})" for n, why in plan["skipped"]))
    if "facts" in plan:
        lines.extend(join_lines(plan))
    return lines


def plan_levels(plan):
    """The levels of a plan as run() takes them back: [{'file', 'layer', 'field', 'title'}]."""
    return [{"file": str(x["path"]), "layer": x.get("layer"), "field": x["field"],
             "title": x.get("title") or x["level"]} for x in plan["levels"]]


def plan_crs_bounds(plan):
    """Coordinate system and bounds (in it) of the smallest level: the polygons the joined boundary will have."""
    small = plan["levels"][-1]
    g, _ = pc.from_wkb_safe(_rows(small, small["wkb"]))
    g = g[~shapely.is_missing(g)]
    g = g[~shapely.is_empty(g)]
    return small["crs"], (tuple(float(v) for v in shapely.total_bounds(g)) if len(g) else None)


def joined_path(out):
    out = Path(out)
    return out.with_name(out.stem + JOINED_SUFFIX + ".gpkg")


def write_joined(plan, path):
    """The joined boundary as one GeoPackage with one field per level. Nested levels: the polygons of the smallest
    level exactly as they are in their file (same geometry, same order, same coordinate system). Crossing levels:
    the pieces of the overlay (plan['pieces'], in the projection of the areas)."""
    path = Path(path)
    small = plan["levels"][-1]
    if any(path.resolve() == x["path"].resolve() for x in plan["levels"]):
        raise UserError(f"the joined boundary {path.name} would replace one of the boundary files; choose another "
                        f"output name")
    pieces = plan.get("pieces")
    if pieces:
        geometry, crs, columns = pieces["wkb"], pieces["crs"], pieces["values"]
    else:
        geometry, crs, columns = _rows(small, small["wkb"]), small["crs"], plan["values"]
    data = []
    for vals in columns:
        nums = [v for v in vals if v is not None]
        if nums and all(isinstance(v, int) for v in nums):
            if len(nums) == len(vals):
                data.append(np.array(vals, dtype=np.int64))
            else:
                data.append(np.array([np.nan if v is None else float(v) for v in vals]))
        elif nums and all(isinstance(v, (int, float)) for v in nums):
            data.append(np.array([np.nan if v is None else float(v) for v in vals]))
        else:
            data.append(np.array([None if v is None else str(v) for v in vals], dtype=object))
    tmp = path.with_name(path.stem + ".tmp" + path.suffix)
    for p in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
        if p.exists():
            p.unlink()
    try:
        pyogrio.raw.write(str(tmp), geometry=geometry, field_data=data,
                          fields=[x["level"] for x in plan["levels"]], geometry_type="Unknown", crs=crs,
                          driver="GPKG", layer=JOINED_LAYER)
        os.replace(tmp, path)
    except OSError as e:
        raise UserError(f"cannot write the joined boundary {path} ({e}). Close it if it is open in QGIS or "
                        f"another program, and run again.")
    finally:
        for p in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
            try:
                p.unlink()
            except OSError:
                pass
    return path


def assign_areas(crop, codes, bparts, bunit, n_units, n_codes, workers=1):
    """Area (m2) of every code in every unit: (inside[n_units, n_codes], outside[n_codes]). A crop polygon
    covered by one boundary polygon is taken whole; a polygon touching several is intersected."""
    inside = np.zeros((n_units, n_codes))
    outside = np.zeros(n_codes)
    if len(crop) == 0:
        return inside, outside
    area = shapely.area(crop)
    if len(bparts) == 0:
        np.add.at(outside, codes, area)
        return inside, outside
    local = threading.local()
    bwkb = shapely.to_wkb(bparts)

    def own():
        """Every thread works on its own copy of the boundary polygons and tree: GEOS prepared geometries
        build their index lazily and must not be shared between threads."""
        if not hasattr(local, "tree"):
            local.parts = shapely.from_wkb(bwkb)
            shapely.prepare(local.parts)
            local.tree = STRtree(local.parts)
        return local.parts, local.tree

    def chunk(ix):
        bparts, tree = own()
        ins = np.zeros((n_units, n_codes))
        g = crop[ix]
        a, b = tree.query(g, predicate="intersects")
        hits = np.bincount(a, minlength=len(ix))
        got = np.zeros(len(ix))
        one = hits[a] == 1
        if one.any():
            cov = shapely.covers(bparts[b[one]], g[a[one]])
            aw, bw = a[one][cov], b[one][cov]
            np.add.at(ins, (bunit[bw], codes[ix[aw]]), area[ix[aw]])
            got[aw] = area[ix[aw]]
            rest = np.ones(len(a), dtype=bool)
            rest[np.flatnonzero(one)[cov]] = False
            a, b = a[rest], b[rest]
        if len(a):
            ia = shapely.area(shapely.intersection(g[a], bparts[b]))
            np.add.at(ins, (bunit[b], codes[ix[a]]), ia)
            np.add.at(got, a, ia)
        out = np.zeros(n_codes)
        np.add.at(out, codes[ix], area[ix] - got)
        return ins, out

    workers = max(1, min(workers, len(crop) // 20_000 + 1))
    with ThreadPoolExecutor(workers) as ex:
        for ins, out in ex.map(chunk, pc._chunks(len(crop), workers, 4)):
            inside += ins
            outside += out
    return inside, outside


# ---------------------------------------------------------------- the field survey (the sheet 'Field data')
# Optional input: the field survey layer. Every field id is one row of the sheet 'Field data', with the attributes
# of the field, the areas per report, the harvest status and the dates the harvest started and was completed.
FIELD_SHEET = "Field data"
F_OUTSIDE = "(outside the field survey)"
ST_NONE, ST_NOT, ST_BEING, ST_DONE = "No Sugarcane Detected", "Not Harvested", "Being Harvested", "Harvested"
ST_GONE = "Not in the field survey"         # an id of the earlier reports that the layer no longer holds
STATUSES = (ST_DONE, ST_BEING, ST_NOT, ST_NONE, ST_GONE)
FIELD_FORMAT_VERSION = 2                  # data format of a workbook that holds field data (1 = without)
# columns that GIS programs add by themselves; they are not carried into the sheet unless asked for
GIS_LEFTOVERS = {"layer", "path", "shape_leng", "shape_le_1", "shape_length", "shape_area", "shape_ar_1",
                 "st_area_sh", "st_length_", "st_area(shape)", "st_length(shape)", "objectid", "objectid_1",
                 "fid", "ogc_fid", "orig_fid"}


def _name_words(name):
    """'field_id', 'FieldID', 'cane ID' -> {'field', 'id'} ..."""
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(name))
    return {w.casefold() for w in re.split(r"[\W_]+", s) if w}


def _col_texts(src, f):
    """_texts of a column of a layer, computed once per column."""
    cache = src.setdefault("_texts", {})
    if f not in cache:
        cache[f] = _texts(src["cols"][f])
    return cache[f]


def _texts(col):
    """The values of a column as texts for comparing columns ('' = no value)."""
    out = []
    for v in np.asarray(col, dtype=object).tolist():
        v = norm_value(v)
        out.append("" if v is None else str(v).strip())
    return out


def field_columns_info(src):
    """{field: (values filled, distinct values)} of a layer read by _read_layer."""
    out = {}
    cache = src.setdefault("_info", {})
    for f in src["fields"]:
        if f not in cache:
            t = [x for x in _col_texts(src, f) if x]
            cache[f] = (len(t), len(set(t)))
        out[f] = cache[f]
    return out


POLY_ID = "(polygon number)"            # the field id 'each polygon is one field': 1, 2, 3 ... in file order
ID_GAP_M = 200.0                        # polygons of one id farther apart than this are not one field
ID_BAD_SHARE = 0.20                     # an id column fails when more than this share of its multi-polygon ids ...
ID_BAD_MIN = 5                          # ... (and at least this many ids) look like different fields
GROUP_MAX = 100                         # a group column of a two-column id: 2 to 100 different values


def id_list(v):
    """The field id as a list of column names: 'field_id' -> ['field_id']; 'mill,field_id' or a list -> both."""
    if v is None or v == "":
        return []
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v]
    v = str(v)
    if v == POLY_ID:
        return [v]
    return [x.strip() for x in v.split(",") if x.strip()]


def id_value(cols):
    """The id as stored and passed on: the column name for one column (as before), a list for two."""
    cols = id_list(cols)
    return cols[0] if len(cols) == 1 else list(cols)


def id_text(cols):
    """'field_id' or 'mill + field_id' (for messages)."""
    return " + ".join(id_list(cols))


def id_shown(key):
    """A field key as text: '12' or 'M1 | 12'."""
    return " | ".join(str(shown(v)) for v in key)


def _id_col(src, f):
    """The values of an id column; POLY_ID gives 1, 2, 3 ... in file order."""
    if f == POLY_ID:
        return np.arange(1, src["n"] + 1, dtype=np.int64)
    return src["cols"][f]


def _id_texts(src, f):
    if f == POLY_ID:
        return [str(i) for i in range(1, src["n"] + 1)]
    return _col_texts(src, f)


def _has_fractions(src, f):
    """True for a number column with decimals (an area or a length of each polygon, not an id or a group)."""
    if not str(src.get("dtypes", {}).get(f, "")).startswith("float"):
        return False
    a = np.asarray(src["cols"][f], dtype=float)
    a = a[~np.isnan(a)]
    return bool(len(a)) and bool((a != np.round(a)).any())


def _metric_geoms(src):
    """The polygons of a layer in metres (the UTM zone of the data), computed once; None without geometry or
    coordinate system."""
    if "_gm" not in src:
        gm = None
        if src.get("wkb") is not None and src.get("crs") and src["n"]:
            try:
                g, _ = pc.from_wkb_safe(src["wkb"])
                ok = ~shapely.is_missing(g)
                if ok.any():
                    crs = pc.resolve_area_crs(None, src["crs"], tuple(shapely.total_bounds(g[ok])), warn=False)
                    if pyproj.CRS(src["crs"]) != crs:
                        g = g.copy()
                        g[ok] = pc.project_geoms(g[ok], src["crs"], crs, pc.n_cpus())
                    gm = g
            except Exception:
                gm = None
        src["_gm"] = gm
    return src["_gm"]


def id_check(src, cols):
    """How well the column(s) `cols` tell the fields of a survey layer apart.
    Rule: an id drawn as several polygons is DOUBTFUL when its polygons differ in a descriptive column (a text or
    whole-number column other than the id; numbers with decimals such as areas differ from polygon to polygon and
    are not compared) or when one of its polygons lies more than ID_GAP_M from every other polygon of the id.
    The id does not identify the fields when at least ID_BAD_MIN ids and more than ID_BAD_SHARE of the ids drawn
    as several polygons are doubtful. Returns {'ids', 'multi', 'doubtful', 'ok'} (polygons without a value in an
    id column are not counted)."""
    key = tuple(cols)
    cache = src.setdefault("_idcheck", {})
    if key in cache:
        return cache[key]
    n = src["n"]
    texts = [_id_texts(src, c) for c in cols]
    group = {}
    gid = np.full(n, -1, dtype=np.int64)
    for i in range(n):
        k = tuple(" ".join(t[i].split()).casefold() for t in texts)
        if all(k):
            gid[i] = group.setdefault(k, len(group))
    n_ids = len(group)
    count = np.bincount(gid[gid >= 0], minlength=n_ids)
    multi = count > 1
    bad = np.zeros(n_ids, dtype=bool)
    if multi.any():
        rows = np.flatnonzero((gid >= 0) & multi[np.maximum(gid, 0)])
        info = field_columns_info(src)
        for f in src["fields"]:
            if f in cols or f.casefold() in GIS_LEFTOVERS or not info[f][0] or _has_fractions(src, f):
                continue
            ft = _col_texts(src, f)
            if any(ft == t for t in texts):
                continue
            code = {}
            c = np.array([code.setdefault(ft[i], len(code)) for i in rows], dtype=np.int64)
            pair = np.unique(gid[rows] * (len(code) + 1) + c)
            bad |= np.bincount(pair // (len(code) + 1), minlength=n_ids) > 1
        gm = _metric_geoms(src)
        if gm is not None:
            todo = multi & ~bad
            by = {}
            for i in rows:
                if todo[gid[i]]:
                    by.setdefault(gid[i], []).append(i)
            for g_, members in by.items():
                geoms = gm[members]
                if shapely.is_missing(geoms).any():
                    continue
                for k in range(len(members)):
                    rest = shapely.union_all(np.delete(geoms, k))
                    if shapely.distance(geoms[k], rest) > ID_GAP_M:
                        bad[g_] = True
                        break
    n_multi, n_bad = int(multi.sum()), int((bad & multi).sum())
    out = {"ids": n_ids, "multi": n_multi, "doubtful": n_bad,
           "ok": not (n_bad >= ID_BAD_MIN and n_bad > ID_BAD_SHARE * n_multi)}
    cache[key] = out
    return out


def pick_id_pair(src):
    """Two columns that together identify the fields, when no single column does: an id-like column (named like
    an id or 'name', else any column with values for half the polygons) and a group column (2 to GROUP_MAX
    different values, filled in every polygon, e.g. a mill, group or zone). Of the pairs that pass id_check, the
    one with the most rows is taken (every polygon its own row is best), then the group column with the fewest
    values, then the column order. Returns (group column, id column) or None."""
    n = src["n"]
    if not n:
        return None
    info = field_columns_info(src)
    usable = [f for f in src["fields"] if f.casefold() not in GIS_LEFTOVERS and not _has_fractions(src, f)]
    named = [f for f in usable if ("id" in _name_words(f) or f.strip().casefold() == "name")
             and info[f][0] >= 0.8 * n and info[f][1] > 1]
    ids = named or [f for f in usable if info[f][0] >= 0.8 * n and info[f][1] >= 0.5 * n]
    groups = [f for f in usable if info[f][0] == n and 2 <= info[f][1] <= GROUP_MAX]
    best = None
    for a in ids:
        for b in groups:
            if b == a or _col_texts(src, a) == _col_texts(src, b):
                continue
            chk = id_check(src, [b, a])
            if not chk["ok"]:
                continue
            rank = (-chk["ids"], info[b][1], src["fields"].index(a), src["fields"].index(b))
            if best is None or rank < best[0]:
                best = (rank, (b, a))
    return best[1] if best else None


def find_field_id(src):
    """The field id of a survey layer: ([column] or [group column, id column], candidates). None when it is not
    clear: candidates then lists the single columns that could all be it (empty when none and no pair does)."""
    got, cand = pick_field_id(src)
    if got is not None:
        return [got], cand
    if cand:
        return None, cand
    pair = pick_id_pair(src)
    return (list(pair) if pair else None), []


def pick_field_id(src):
    """The column that holds the field id, when it is clear: (column or None, candidates).
    Candidates are columns named like an id (a word 'id' in the name, e.g. field_id) or 'name', filled in at least
    80 % of the polygons and with at least as many different values as half the polygons. Candidates holding the
    same values count as one (an id-named one is taken first, then the first in file order). Without such a column:
    the only column whose values are all filled and all different. Numbers with decimals (areas) are never the
    id, and a column that fails id_check (e.g. an id that starts again at 1 in each mill) is not a candidate."""
    n = src["n"]
    info = field_columns_info(src)
    named = [f for f in src["fields"] if f.casefold() not in GIS_LEFTOVERS
             and ("id" in _name_words(f) or f.strip().casefold() == "name") and not _has_fractions(src, f)]
    cand = [f for f in named if n and info[f][0] >= 0.8 * n and info[f][1] >= 0.5 * n]
    cand = [f for f in cand if id_check(src, [f])["ok"]]
    if not cand:
        cand = [f for f in src["fields"] if f.casefold() not in GIS_LEFTOVERS and n and info[f] == (n, n)
                and not _has_fractions(src, f)]
    groups = {}
    for f in cand:
        groups.setdefault(tuple(_col_texts(src, f)), []).append(f)
    if len(groups) != 1:
        return None, cand
    same = next(iter(groups.values()))
    best = [f for f in same if "id" in _name_words(f)] or same
    return best[0], cand


def default_field_columns(src, id_col):
    """The attribute columns carried into the sheet by default: every column with at least one value, in file
    order, without the id column(s), GIS leftovers and columns that hold exactly the values of an id column.
    Returns (columns, {reason: [columns left out]})."""
    info = field_columns_info(src)
    ids = id_list(id_col)
    idts = [_col_texts(src, c) for c in ids if c in src["cols"]]
    cols, out = [], {"empty": [], "made by GIS programs": [], "the same as the id": []}
    for f in src["fields"]:
        if f in ids:
            continue
        if not info[f][0]:
            out["empty"].append(f)
        elif f.casefold() in GIS_LEFTOVERS:
            out["made by GIS programs"].append(f)
        elif any(_col_texts(src, f) == t for t in idts):
            out["the same as the id"].append(f)
        else:
            cols.append(f)
    return cols, {k: v for k, v in out.items() if v}


def _one_column(src, g, name):
    if g in src["fields"] or g == POLY_ID:
        return g
    low = [f for f in src["fields"] if f.casefold() == str(g).casefold()]
    if len(low) == 1:
        return low[0]
    raise UserError(f"the field survey layer {name} has no column '{g}'; its columns: "
                    + (", ".join(src["fields"]) or "none"))


def resolve_field_id(src, given, name):
    """The id column(s) as a list: the one or two given (any case; 'col' or 'colA,colB'), else the ones found by
    find_field_id; UserError when unclear."""
    if given:
        if isinstance(given, str) and (given in src["fields"] or given == POLY_ID):
            return [given]
        cols = [_one_column(src, g, name) for g in id_list(given)]
        if len(cols) > 2 or len(set(cols)) != len(cols):
            raise UserError(f"--field-id takes one column or two different columns (GROUP,ID); it got "
                            f"{', '.join(cols)}")
        return cols
    got, cand = find_field_id(src)
    if got is None:
        why = (f"several columns could be the field id ({', '.join(cand)})" if cand else
               "no column and no pair of columns is clearly the field id (named like an id and different for "
               "every field; an id that starts again in each mill or group needs the group column too)")
        raise UserError(f"cannot tell which column of the field survey layer {name} holds the field id: {why}. "
                        f"Give it with --field-id COLUMN, or --field-id GROUP_COLUMN,ID_COLUMN when the id starts "
                        f"again in each group (its columns: {', '.join(src['fields']) or 'none'}).")
    return got


def resolve_field_columns(src, given, id_col, name):
    """The columns carried into the sheet: the list given (names in any case), else the default list."""
    if given is None:
        return default_field_columns(src, id_col)[0]
    ids = id_list(id_col)
    out = []
    for g in given:
        g = str(g).strip()
        if not g:
            continue
        hit = [f for f in src["fields"] if f == g] or [f for f in src["fields"] if f.casefold() == g.casefold()]
        if len(hit) != 1:
            raise UserError(f"the field survey layer {name} has no column '{g}'; its columns: "
                            + ", ".join(src["fields"]))
        if hit[0] not in ids and hit[0] not in out:
            out.append(hit[0])
    return out


DATE_TEXT = re.compile(r"(\d{4})[-/](\d{2})[-/](\d{2})(?:[T ].*)?$")


def attr_value(v, is_date):
    """A value of a carried column as written in a cell: a date field gives a date (an impossible date: empty)."""
    if is_date:
        if v is None:
            return None
        if isinstance(v, np.datetime64):
            if np.isnat(v):
                return None
            return v.astype("datetime64[D]").item()
        m = DATE_TEXT.match(str(v).strip())
        if m:
            try:
                return dt.date(*(int(x) for x in m.groups()))
            except ValueError:
                return None
        return None
    v = norm_value(v)
    return clean_text(v) if isinstance(v, str) else v


_FIELD_MEMO = {}          # the last field survey layer read: {'key', 'src'} (it may be read for the levels too)


def read_field_layer(path, layer=None):
    """The field survey layer, read once (geometry and every column); a date that does not exist does not stop
    the read (the date columns are then read as text)."""
    sig = file_sig(path)
    key = (str(Path(path).resolve()), layer, sig.get("size"), sig.get("mtime"))
    if _FIELD_MEMO.get("key") != key:
        _FIELD_MEMO.clear()
        _FIELD_MEMO.update(key=key, src=_read_layer(path, layer, True, "field survey", dates_as_text=True))
    return _FIELD_MEMO["src"]


def prepare_fields(src, id_col, columns, area_crs, workers=1, notes=None, assume_crs=None):
    """The fields ready for the assignment of the crop: one unit per field id (id_col: one or two columns).
    Returns {'ids' (a tuple of the id values per field), 'parts', 'punit' (field of each part), 'survey' (m2 per
    field, every overlap counted once), 'attrs' (the carried values of each field, from its largest polygon),
    'columns', 'id_cols', 'id_col' (text), 'n', 'multi', 'multi_diff', 'no_id', 'overlap' (m2), 'check'
    (id_check)}."""
    id_cols = id_list(id_col)
    name = src.get("name") or "field survey"
    g, bad = pc.from_wkb_safe(src["wkb"])
    lcrs = src["crs"] or assume_crs
    if lcrs is None:
        raise UserError(f"the field survey layer {name} has no coordinate system (.prj missing)")
    keep = ~shapely.is_missing(g)
    keep[keep] = ~shapely.is_empty(g[keep])
    if keep.any() and pyproj.CRS(lcrs) != area_crs:
        g = g.copy()
        g[keep] = pc.project_geoms(g[keep], lcrs, area_crs, workers)
    rep = {"unreadable": bad} if bad else {}
    parts, prow = pc.clean_polygons(g, workers, rep)
    note = pc.input_note("field survey", rep)
    if note and notes is not None:
        print(f"NOTE: {note}")
        notes.append(note)
    n = src["n"]
    keys, merged = row_keys([np.asarray(_id_col(src, c), dtype=object) for c in id_cols], n)
    twin_note(merged, notes, "field survey", "field id", "field")
    uniq = {}
    unit_of_row = np.array([uniq.setdefault(k, len(uniq)) for k in keys], dtype=np.int64)
    ids = list(uniq)
    n_ids = len(ids)
    row_area = np.bincount(prow, weights=shapely.area(parts), minlength=n) if len(parts) else np.zeros(n)
    parts, prow, overlap = first_wins(parts, prow, workers)
    punit = unit_of_row[prow]
    survey = np.bincount(punit, weights=shapely.area(parts), minlength=n_ids) if len(parts) else np.zeros(n_ids)
    # the attributes of a field drawn as several polygons: those of its largest polygon (first in file order on a tie)
    order = np.lexsort((-row_area, unit_of_row))
    head = order[np.r_[True, unit_of_row[order][1:] != unit_of_row[order][:-1]]] if n else order
    rep_row = np.zeros(n_ids, dtype=np.int64)
    rep_row[unit_of_row[head]] = head
    count = np.bincount(unit_of_row, minlength=n_ids)
    multi = count > 1
    differ = np.zeros(n_ids, dtype=bool)
    attrs = []
    for f in columns:
        col = np.asarray(src["cols"][f], dtype=object)
        is_date = src.get("dtypes", {}).get(f, "").startswith("datetime")
        attrs.append([attr_value(col[r], is_date) for r in rep_row])
        if multi.any():
            rows = np.flatnonzero(multi[unit_of_row])
            allt = _col_texts(src, f)
            texts = [allt[i] for i in rows]
            code = {}
            c = np.array([code.setdefault(t, len(code)) for t in texts], dtype=np.int64)
            pair = np.unique(unit_of_row[rows] * (len(code) + 1) + c)
            differ |= np.bincount(pair // (len(code) + 1), minlength=n_ids) > 1
    no_id = int(sum(1 for k in keys if any(v is None for v in k)))
    return {"ids": ids, "parts": parts, "punit": punit, "survey": survey,
            "attrs": [list(r) for r in zip(*attrs)] if attrs else [[] for _ in ids], "columns": list(columns),
            "id_cols": id_cols, "id_col": id_text(id_cols), "n": n, "check": id_check(src, id_cols),
            "multi": int(multi.sum()), "multi_polygons": int(count[multi].sum()),
            "multi_diff": int((differ & multi).sum()), "no_id": no_id, "overlap": overlap, "crs": lcrs}


def field_notes(fl, unit, notes, warns=None):
    """The NOTE lines on the field survey: fields drawn as several polygons, polygons without id, overlaps; a
    WARNING when the id does not identify the fields (id_check)."""
    out = []
    chk = fl.get("check") or {}
    if warns is not None and chk and not chk["ok"]:
        many = "columns" if len(fl["id_cols"]) > 1 else "column"
        warn(warns, f"field survey: the id {many} {fl['id_col']} probably do{'' if many == 'columns' else 'es'} not "
                    f"identify the fields: {chk['doubtful']:,} of the {chk['multi']:,} ids drawn as several polygons "
                    f"look like different fields (their polygons have different attribute values or lie more than "
                    f"{ID_GAP_M:.0f} m apart), and each of them is ONE row of the sheet. Give the column that "
                    f"identifies a field with --field-id COLUMN, or two columns with --field-id GROUP_COLUMN,ID_COLUMN "
                    f"when the id starts again in each mill or group.")
    if fl["multi"]:
        out.append(f"field survey: {pc.plural(fl['multi'], 'field id')} {'is' if fl['multi'] == 1 else 'are'} drawn "
                   f"as several polygons ({fl['multi_polygons']:,} polygons); each id is one row (areas summed, "
                   f"overlaps counted once) with the attributes of its largest polygon. "
                   + (f"{fl['multi_diff']:,} of these ids {'has' if fl['multi_diff'] == 1 else 'have'} "
                      f"different attribute values in their polygons."
                      if fl["multi_diff"] else "Their polygons have the same attribute values."))
    if fl["no_id"]:
        out.append(f"field survey: {pc.plural(fl['no_id'], 'polygon')} {'has' if fl['no_id'] == 1 else 'have'} no "
                   f"field id; together they are the row '{NO_VALUE}'.")
    if round(fl["overlap"] / unit.m2, unit.decimals) > 0:           # (only when it shows in the unit)
        out.append(f"field survey: polygons overlap each other ({pc.area_text(fl['overlap'] / unit.m2, unit)} "
                   f"{unit.text} in all); the shared part is counted once, for the polygon that comes first in the "
                   f"file.")
    for n in out:
        print(f"NOTE: {n}")
        notes.append(n)


def pct_round(part, whole):
    """A share as a whole percent, rounded half up (as Excel's ROUND does); None without a whole."""
    if whole <= 0:
        return None
    return int(math.floor(round(100.0 * part / whole, 9) + 0.5))        # (round(..., 9): 99.4999999 is 99.5)


def field_status(tab, key, eps):
    """(status, start date, completion date) of one field from its history in `tab` (a Table3).
    P = harvested % rounded to a whole percent. No crop on the last report -> 'No Sugarcane Detected'; P = 0 ->
    'Not Harvested'; 1..99 -> 'Being Harvested'; 100 -> 'Harvested'. Start = the first report from which P stays
    at 1 or more up to the last report; completion = the first report from which P stays at 100. So the status
    and the two dates never contradict each other (a start date only when the harvest has started, a completion
    date only when the field is harvested)."""
    ps = []
    for d in tab.dates:
        t = tab.at(key, d)
        ps.append(pct_round(tab.at(key, d, HARVEST), t) if t >= eps else None)
    last = ps[-1]
    if last is None:
        return ST_NONE, None, None
    status = ST_NOT if last <= 0 else ST_DONE if last >= 100 else ST_BEING

    def since(ok):
        i = len(ps)
        while i > 0 and ps[i - 1] is not None and ok(ps[i - 1]):
            i -= 1
        return dt.date.fromisoformat(tab.dates[i]) if i < len(ps) else None
    start = since(lambda p: p >= 1) if status in (ST_BEING, ST_DONE) else None
    done = since(lambda p: p >= 100) if status == ST_DONE else None
    return status, start, done


PARTS_ENV = "HARVEST_STATS_PARTS"          # force the number of parts the report is read in (tests)
NEED_FACTOR = {".geojson": 8.0, ".json": 8.0}      # memory needed at once = file size x factor ...
NEED_FACTOR_DEFAULT = 12.0                         # ... measured: a 133 MB shapefile peaks at 1.4 GB


def report_size(path):
    p = Path(path)
    files = pc.file_set(p, (".shp", ".dbf")).values() if p.suffix.lower() == ".shp" else [p]
    return sum(q.stat().st_size for q in files if q.exists())


def plan_parts(report, n_features):
    """How many parts to read the report in so that it fits the free memory: (parts, facts for the note).
    The machine is read now: memory available minus the buffer kept for other programs (the rule of the
    other tools: 20 % of it, between 0.5 and 1 GB). A report that fits is read at once."""
    avail = pc.available_memory()
    budget = max(avail - pc.memory_buffer_bytes(None, available=avail), 256 * 1024 ** 2)
    need = report_size(report) * NEED_FACTOR.get(Path(report).suffix.lower(), NEED_FACTOR_DEFAULT)
    parts = max(1, math.ceil(need / budget))
    parts = max(1, min(parts, max(1, n_features // 2000)))        # never parts of a few features
    forced = os.environ.get(PARTS_ENV, "").strip()
    if forced.isdigit() and int(forced) > 0:
        parts = max(1, min(int(forced), max(1, n_features)))
    return parts, {"available": avail, "budget": budget, "need": need}


def drop_copies(crop, codes):
    """Exact copies among the report polygons: (keep mask, area dropped, area of copies with another code).
    A copy with the same class is counted once; a copy with another class is kept (both are counted) and its
    area is reported, because the tool cannot know which class is right."""
    n = len(crop)
    keep = np.ones(n, dtype=bool)
    if n < 2:
        return keep, 0.0, 0.0
    area = shapely.area(crop)
    key = np.round(np.column_stack([shapely.bounds(crop), area]), 3)
    _, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    inv = np.asarray(inv).ravel()
    same, other = 0.0, 0.0
    for g in np.flatnonzero(cnt > 1):
        idx = np.flatnonzero(inv == g)
        seen = []
        for i in idx:
            twin = next((j for j in seen if shapely.equals(crop[i], crop[j])), None)
            if twin is None:
                seen.append(i)
            elif any(codes[j] == codes[i] and shapely.equals(crop[i], crop[j]) for j in seen):
                keep[i] = False
                same += float(area[i])
            else:
                seen.append(i)
                other += float(area[i])
    return keep, same, other


def overlap_inside(crop, workers=1):
    """Area (m2) that polygons of the report share with each other, found the cheap way: a point inside each
    polygon is looked up in the other polygons, and the shared area of every pair found is measured. It finds
    copies, polygons inside others and large overlaps (a thin overlap along an edge can be missed), in a few
    seconds for half a million polygons."""
    n = len(crop)
    if n < 2:
        return 0.0
    tree = STRtree(crop)
    pts = shapely.point_on_surface(crop)

    def chunk(ix):
        a, b = tree.query(pts[ix], predicate="within")
        a = ix[a]
        m = a != b
        return a[m], b[m]
    workers = max(1, min(workers, n // 20_000 + 1))
    with ThreadPoolExecutor(workers) as ex:
        got = list(ex.map(chunk, pc._chunks(n, workers, 4)))
    a = np.concatenate([g[0] for g in got])
    b = np.concatenate([g[1] for g in got])
    if not len(a):
        return 0.0
    pairs = np.unique(np.column_stack([np.minimum(a, b), np.maximum(a, b)]), axis=0)
    return float(shapely.area(shapely.intersection(crop[pairs[:, 0]], crop[pairs[:, 1]])).sum())


def compute_report(boundary, fields, report, class_field, area_crs, unit, workers=1, notes=None, assume=None,
                   code_map=None, fl=None):
    """Areas of the report per unit and code, in the unit. Returns dict with values {key: {code: area}},
    outside {code: area}, totals {code: area}, codes (as found in the file), counts. The report is read in
    as many parts as the free memory asks for (plan_parts); the areas of the parts are added up.
    fl = the fields (prepare_fields), optional: the same crop polygons are then also assigned to the fields
    (fvalues {(id,): {code: area}}, foutside {code: area}); with fl['want_levels'] every field also gets the
    boundary unit holding the largest share of its area (fl['units'])."""
    pc.tick("reading the boundary layer")
    bparts, bunit, keys, overlap_m2, nfeat = boundary_units(boundary, fields, area_crs, workers, notes,
                                                            assume.get("boundary") if assume else None)
    n_f = len(fl["ids"]) if fl is not None else 0
    finside, foutside = np.zeros((n_f, 0)), np.zeros(0)
    if fl is not None and fl.get("want_levels"):
        pc.tick("finding the boundary unit of every field")
        sh = parent_shares({"parts": fl["parts"], "prow": fl["punit"], "n": n_f},
                           {"parts": bparts, "prow": bunit, "n": len(keys)}, workers)
        fl["units"] = [keys[b] if b >= 0 else None for b in sh["best"]]
    pc.tick(f"reading the report ({Path(report).name})")
    try:
        n_rows = int(pc.vector_info(report).get("features") or 0)
    except Exception:
        n_rows = 0
    n_parts, mem = plan_parts(report, n_rows)
    gb = 1024 ** 3
    if n_parts > 1:
        n = (f"memory: {mem['available'] / gb:.1f} GB free; the report would need about {mem['need'] / gb:.1f} GB "
             f"at once, so it is read in {n_parts} parts (same result, a little slower).")
        print(f"NOTE: {n}")
        if notes is not None:
            notes.append(n)
    step = math.ceil(n_rows / n_parts) if n_parts > 1 else None
    found, cidx = [], {}
    inside = np.zeros((len(keys), 0))
    outside = np.zeros(0)
    totals = np.zeros(0)
    counts, n_crop = {}, 0
    dup_same = dup_other = shared = 0.0
    for k in range(n_parts):
        part = None if step is None else (k * step, step)
        crop, crow, data, _ = read_polygons(report, [class_field], area_crs, "report",
                                            assume.get("report") if assume else None, workers, notes,
                                            part=part, counts=counts)
        raw = np.asarray(data[0], dtype=object) if len(data) else np.array([], dtype=object)
        row_codes = [code_text(v) for v in raw]
        if code_map:
            row_codes = [code_map.get(c, c) for c in row_codes]
        new = sorted(set(row_codes) - set(cidx), key=natural_key)
        if new:                                           # a code first seen in this part: one more column
            for c in new:
                cidx[c] = len(found)
                found.append(c)
            inside = np.hstack([inside, np.zeros((len(keys), len(new)))])
            outside = np.concatenate([outside, np.zeros(len(new))])
            totals = np.concatenate([totals, np.zeros(len(new))])
            if fl is not None:
                finside = np.hstack([finside, np.zeros((n_f, len(new)))])
                foutside = np.concatenate([foutside, np.zeros(len(new))])
        codes = np.array([cidx[row_codes[r]] for r in crow], dtype=np.int64) if len(crow) else np.zeros(0, np.int64)
        keep, d_same, d_other = drop_copies(crop, codes)
        dup_same += d_same
        dup_other += d_other
        if not keep.all():
            crop, codes = crop[keep], codes[keep]
        shared += overlap_inside(crop, workers)
        if k == 0:
            many = "" if n_parts == 1 else f" in part 1 of {n_parts}"
            pc.tick(f"{pc.plural(len(crop), 'crop polygon')}{many} and "
                    f"{pc.plural(len(bparts), 'boundary polygon')}: assigning areas")
        ins, out = assign_areas(crop, codes, bparts, bunit, len(keys), len(found), workers)
        inside += ins
        outside += out
        if fl is not None:
            fi, fo = assign_areas(crop, codes, fl["parts"], fl["punit"], n_f, len(found), workers)
            finside += fi
            foutside += fo
        if len(crop):
            np.add.at(totals, codes, shapely.area(crop))
        n_crop += int(len(crop))
        del crop, crow, data, raw, row_codes, codes, ins, out
    note = pc.input_note("report", counts)
    if note:
        print(f"NOTE: {note}")
        if notes is not None:
            notes.append(note)
    land = np.bincount(bunit, weights=shapely.area(bparts), minlength=len(keys)) if len(bparts) else np.zeros(len(keys))
    order = sorted(range(len(found)), key=lambda i: natural_key(found[i]))      # codes in natural order
    found = [found[i] for i in order]
    inside, outside, totals = inside[:, order], outside[order], totals[order]
    f = 1.0 / unit.m2
    values = {}
    for u, k in enumerate(keys):
        if inside[u].any():
            values[k] = {c: float(inside[u, i]) * f for i, c in enumerate(found) if inside[u, i] != 0}
    fextra = {}
    if fl is not None:
        finside, foutside = finside[:, order], foutside[order]
        fvalues = {}
        for u in np.flatnonzero(finside.any(axis=1)):
            fvalues[fl["ids"][u]] = {c: float(finside[u, i]) * f for i, c in enumerate(found) if finside[u, i] != 0}
        fextra = {"fvalues": fvalues,
                  "foutside": {c: float(foutside[i]) * f for i, c in enumerate(found) if foutside[i] != 0}}
    return {**fextra, "values": values,
            "outside": {c: float(outside[i]) * f for i, c in enumerate(found) if outside[i] != 0},
            "totals": {c: float(totals[i]) * f for i, c in enumerate(found)}, "codes": found,
            "n_crop": n_crop, "n_features": nfeat, "n_keys": len(keys), "all_keys": keys,
            "overlap": overlap_m2 * f, "parts": n_parts, "dup_same": dup_same * f, "dup_other": dup_other * f, "shared": shared * f,
            "too_much": float(np.clip(inside.sum(axis=1) - land - pc.NOISE_M2, 0, None).sum()) * f}


# ---------------------------------------------------------------- the hidden data sheet
def _data_lines(values):
    """Sorted text lines of the per-unit numbers (the checksum is computed on them)."""
    lines = []
    for key, by_date in values.items():
        kj = json.dumps(OUTSIDE_KEY if key == OUTSIDE_KEY else list(key), ensure_ascii=True)
        for d, by_code in by_date.items():
            for c, a in by_code.items():
                lines.append((kj, d, c, repr(float(a))))
    lines.sort()
    return lines


def checksum(lines):
    h = hashlib.sha1()
    for t in lines:
        h.update(("\t".join(t) + "\n").encode("utf-8"))
    return h.hexdigest()


FIELD_TAG = "field"          # first item of a field line in the checksum (a unit line has none)


def _field_lines(fvalues):
    """Sorted lines of the per-field numbers: ONE line per field, all its dates and classes as JSON (exact repr
    texts). A season of many reports and 100,000 fields stays far below Excel's 1,048,576 rows."""
    lines = []
    for key, by_date in fvalues.items():
        kj = json.dumps(OUTSIDE_KEY if key == OUTSIDE_KEY else list(key), ensure_ascii=True)
        body = {d: {c: repr(float(a)) for c, a in by_code.items()} for d, by_code in by_date.items()}
        lines.append((kj, json.dumps(body, ensure_ascii=True, sort_keys=True)))
    lines.sort()
    return lines


def write_data_sheet(wb, meta, values, fvalues=None):
    """The very hidden sheet: meta rows, the per-unit numbers ('v' rows) and, with a field survey, the per-field
    numbers ('f' rows, after a 'fielddata' row). One checksum covers both; without field data the sheet is
    exactly what it was before field data existed (data format 1)."""
    ws = wb.create_sheet(DATA_SHEET)
    ws.sheet_state = "veryHidden"
    lines = _data_lines(values)
    flines = _field_lines(fvalues) if fvalues is not None else None
    version = FORMAT_VERSION
    meta = dict(meta, rows=len(lines))
    if flines is not None:
        version = FIELD_FORMAT_VERSION
        meta.update(field_rows=len(flines), format_version=version)
        meta["checksum"] = checksum(lines + [(FIELD_TAG, *t) for t in flines])
    else:
        meta["checksum"] = checksum(lines)
    ws.append([TOOL, str(version), "machine-readable copy for the next run; do not edit"])
    for k in sorted(meta):
        ws.append(["meta", k, json.dumps(meta[k], ensure_ascii=True, sort_keys=True)])
    ws.append(["data", "key", "date", "code", "area"])
    for t in lines:              # text only (keys are JSON, areas repr): exact, never a formula
        ws.append(["v", *t])
    if flines is not None:
        ws.append(["fielddata", "key", "areas by date and class"])
        for t in flines:
            ws.append(["f", *t])
    return ws


def read_previous(path):
    """The history stored in a workbook of this tool: (meta, values {key: {date: {code: area}}}, labels)."""
    meta, values, labels, _ = read_previous_all(path)
    return meta, values, labels


def read_previous_all(path):
    """Like read_previous, plus the per-field history ({(id,): {date: {code: area}}}; None when the workbook
    holds no field data)."""
    p = Path(path)
    if not p.is_file():
        raise UserError(f"previous workbook not found: {p}")
    if p.suffix.lower() not in (".xlsx", ".xlsm"):
        raise UserError(f"the previous workbook must be an .xlsx file written by this tool: {p.name}")
    try:
        wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
    except Exception as e:
        raise UserError(f"cannot open the previous workbook {p.name} ({str(e).splitlines()[0][:150]})")
    try:
        if DATA_SHEET not in wb.sheetnames:
            raise UserError(f"{p.name}: {NOT_OURS}. Give the workbook that this tool wrote for the previous report.")
        rows = wb[DATA_SHEET].iter_rows(values_only=True)
        try:
            head = next(rows)
            if head[0] != TOOL:
                raise ValueError("unknown first row")
            version = int(head[1])
            meta, lines, flines, data, fdata = {}, [], [], False, False
            for r in rows:
                r = tuple(r) + (None,) * 5
                if r[0] == "meta" and not data:
                    meta[str(r[1])] = json.loads(r[2])
                elif r[0] == "data" and not fdata:
                    data = True
                elif r[0] == "v" and data and not fdata:
                    lines.append((str(r[1]), str(r[2]), str(r[3]), str(r[4])))
                elif r[0] == "fielddata" and data:
                    fdata = True
                elif r[0] == "f" and fdata:
                    flines.append((str(r[1]), str(r[2])))
                elif r[0] is None and r[1] is None:
                    continue
                else:
                    raise ValueError("unexpected row")
            if version > FIELD_FORMAT_VERSION:
                raise UserError(f"{p.name} was written by a newer version of this tool (data format {version}); "
                                f"use the newer tool")
            if meta.get("tool") != TOOL or meta.get("rows") != len(lines):
                raise ValueError("row count")
            has_fields = "field_rows" in meta or fdata
            if has_fields and (meta.get("field_rows") != len(flines) or not meta.get("fields")):
                raise ValueError("field row count")
            every = sorted(lines) + ([(FIELD_TAG, *t) for t in sorted(flines)] if has_fields else [])
            if checksum(every) != meta.get("checksum"):
                raise ValueError("checksum")

            def parse(rows_):
                out = {}
                for kj, d, c, a in rows_:
                    k = json.loads(kj)
                    key = OUTSIDE_KEY if k == OUTSIDE_KEY else tuple(k)
                    dt.date.fromisoformat(d)
                    out.setdefault(key, {}).setdefault(d, {})[c] = float(a)
                return out
            values = parse(lines)
            fvalues = None
            if has_fields:
                fvalues = {}
                for kj, body in flines:
                    k = json.loads(kj)
                    key = OUTSIDE_KEY if k == OUTSIDE_KEY else tuple(k)
                    for d, by_code in json.loads(body).items():
                        dt.date.fromisoformat(d)
                        fvalues.setdefault(key, {})[d] = {c: float(a) for c, a in by_code.items()}
            for k in ("unit", "crs", "levels", "reports"):
                if k not in meta:
                    raise ValueError(f"missing {k}")
        except UserError:
            raise
        except Exception as e:
            raise UserError(f"{p.name}: {NOT_OURS} (the hidden data sheet is damaged: {e}). Give the workbook that "
                            f"this tool wrote for the previous report.")
        labels = read_labels(wb, meta)
    finally:
        wb.close()
    return meta, values, labels, fvalues


def read_labels(wb, meta):
    """Headers of code columns the user renamed in the visible Stats sheet: {(code, date): text}. A cell is
    taken only when it is at the place this tool wrote it, not empty and not one of the tool's own headers
    (then the columns were moved and nothing is taken)."""
    out = {}
    spec = meta.get("code_columns") or {}
    sheet, row, cols = spec.get("sheet"), spec.get("row"), spec.get("columns") or []
    if not cols or sheet not in wb.sheetnames:
        return out
    try:
        cells = next(wb[sheet].iter_rows(min_row=row, max_row=row, values_only=True))
    except Exception:
        return out
    ours = set(spec.get("all_headers") or [])
    for c in cols:
        i = c["col"] - 1
        v = cells[i] if i < len(cells) else None
        if isinstance(v, str) and v.strip() and v.strip() != c["header"] and v.strip() not in ours:
            out[(c["code"], c["date"])] = clean_text(v, 250)
    return out


def merge_labels(old, new):
    """Labels of earlier workbooks plus the renames read now (a rename wins)."""
    out = {(x["code"], x["date"]): x["text"] for x in (old or [])}
    out.update(new or {})
    return out


def label_name(text, d):
    """'Cloud on 05-01-2026' (or its Thai form) for the date d -> 'Cloud'; None when the text has no such tail."""
    for en_th in TEXTS["on_date"]:
        tail = en_th.format(name="", d=dmy(d))
        if text.endswith(tail) and text[:-len(tail)].strip():
            return text[:-len(tail)].strip()
    return None


def code_label(code, labels):
    """The name the user gave a code (the last renamed header ending in ' on DD-MM-YYYY', in English or Thai),
    else None."""
    best = None
    for (c, d), text in sorted(labels.items(), key=lambda kv: kv[0][1]):
        name = label_name(text, d) if c == code else None
        if name is not None:
            best = name
    return best


def _dbf_distinct(path, field):
    """Distinct values of one attribute of a shapefile, read straight from the .dbf column (no geometry, no
    record objects: a few hundredths of a second for a million rows). None when the file is not as expected."""
    p = Path(path)
    dbf = next((q for q in (p.with_suffix(".dbf"), p.with_suffix(".DBF")) if q.is_file()), None)
    if dbf is None:
        return None
    with open(dbf, "rb") as f:
        head = f.read(32)
        if len(head) < 32:
            return None
        nrec = int.from_bytes(head[4:8], "little")
        hlen = int.from_bytes(head[8:10], "little")
        rlen = int.from_bytes(head[10:12], "little")
        offset, found = 1, None
        while True:
            d = f.read(32)
            if len(d) < 32 or d[0] == 0x0D:
                break
            name = d[:11].split(b"\0")[0].decode("ascii", "ignore")
            if name == field:
                found = (offset, d[16], chr(d[11]))
                break
            offset += d[16]
    if found is None or rlen <= 0 or dbf.stat().st_size < hlen + nrec * rlen:
        return None
    if nrec == 0:
        return []
    off, length, kind = found
    rows = np.memmap(dbf, dtype=np.uint8, mode="r", offset=hlen, shape=(nrec, rlen))
    col = np.ascontiguousarray(rows[:, off:off + length]).view(f"S{length}").ravel()
    vals = np.unique(col[rows[:, 0] != 0x2A])                     # 0x2A marks a deleted record
    del rows
    out = []
    for v in vals:
        if any(c > 127 for c in v):
            return None                                           # text in a code page: let the reader decode it
        t = v.decode("ascii").strip()
        if kind in "NF":
            if t in ("", "*" * len(t)):
                out.append(None)
            else:
                x = float(t)
                out.append(int(x) if x == int(x) else x)
        elif kind == "C":
            out.append(t or None)
        else:
            return None
    return out


def distinct_values(path, field):
    """Distinct values of one attribute of a layer, the fastest way the format allows."""
    p = Path(path)
    if p.suffix.lower() == ".shp":
        try:
            got = _dbf_distinct(p, field)
            if got is not None:
                return got
        except Exception:
            pass
    return list(pc.vector_read(p, read_geometry=False, columns=[field])[3][0])


def report_codes(report, class_field):
    """Every class code of the report as text, in natural order (attributes only); [] when it cannot be read."""
    try:
        return sorted({code_text(v) for v in distinct_values(report, class_field)}, key=natural_key)
    except Exception:
        return []


def other_codes(report, class_field, code_map=None):
    """The class codes of the report other than 81 and 82 (after `code_map`), as texts, in natural order."""
    found = {(code_map or {}).get(c, c) for c in report_codes(report, class_field)}
    return sorted((c for c in found if c not in (REMAIN, HARVEST)), key=natural_key)


KNOWN_HARVESTED = ("332", "215")          # 'harvested' in other code tables of the same family of reports
KNOWN_REMAINING = ("333",)


def make_code_map(harvested=None, remaining=None):
    """{code in the file: '82' or '81'} from the two optional codes (texts as code_text gives them)."""
    h = None if harvested in (None, "") else code_text(harvested)
    r = None if remaining in (None, "") else code_text(remaining)
    if h is not None and h == r:
        raise UserError("the harvested class and the remaining class cannot be the same code")
    out = {}
    if h not in (None, HARVEST):
        out[h] = HARVEST
    if r not in (None, REMAIN):
        out[r] = REMAIN
    return out


def code_map_text(code_map):
    names = {HARVEST: "harvested (82)", REMAIN: "remaining cane (81)"}
    return ", ".join(f"class {c} = {names[t]}" for c, t in sorted(code_map.items(), key=lambda kv: kv[1], reverse=True))


def ask_code_map(report, class_field, prev_map=None, given=None):
    """Question mode: when the report has no class 82, ask which of its classes is harvested (and, without a
    class 81, which one is remaining cane). A season keeps the answer of its first report."""
    if prev_map:
        print(f"   Classes as in the previous workbook: {code_map_text(prev_map)}.")
        return dict(prev_map)
    codes = report_codes(report, class_field)
    cand = [c for c in codes if c not in (REMAIN, HARVEST, NO_VALUE)]
    if HARVEST in codes or not cand:
        return {}
    given = given or {}
    g_h = next((c for c, t in given.items() if t == HARVEST), None)
    g_r = next((c for c, t in given.items() if t == REMAIN), None)
    print(f"   The report has no class 82 (harvested). Its classes: {', '.join(codes)}.")

    def pick(allowed):
        def check(a):
            a = code_text(a)
            if a == "0":
                return "", None
            return (a, None) if a in allowed else (None, f"Type one of: {', '.join(allowed)}, or 0.")
        return check
    h_def = g_h or next((c for c in KNOWN_HARVESTED if c in cand), "0")
    h = pc.ask_text("   Which class is harvested? (0 = none: nothing is harvested yet)", h_def, pick(cand))
    if not h:
        return {}
    rest = [c for c in cand if c != h]
    r = ""
    if REMAIN not in codes and rest:
        r_def = g_r or next((c for c in KNOWN_REMAINING if c in rest), rest[0] if len(rest) == 1 else "0")
        r = pc.ask_text("   Which class is remaining cane? (0 = no single one: every other class is remaining)",
                        r_def, pick(rest))
    return make_code_map(h, r or None)


def class_name_check(a):
    """A name for a class code: any short text."""
    name = clean_text(a, 60)
    return (name, None) if name else (None, "Type a name, or press Enter to keep the code.")


def parse_class_names(text):
    """'282=Cloud,232=Smoke' -> {'282': 'Cloud', '232': 'Smoke'}."""
    out = {}
    for part in (split_list(text) if text else []):
        if not part:
            continue
        code, sep, name = part.partition("=")
        name = clean_text(name, 60)
        if not sep or not code.strip() or not name:
            raise UserError(f"--class-names: write CODE=NAME, comma separated (got '{part}')")
        out[code.strip()] = name
    return out


# ---------------------------------------------------------------- the table
class Table3:
    """The finest-level rows and every derived number, from the history (values in the unit)."""

    def __init__(self, values, reports, levels, labels, unit, all_keys=(), keep_empty=True):
        self.reports = sorted(reports, key=lambda r: r["date"])
        self.dates = [r["date"] for r in self.reports]
        self.levels, self.labels, self.unit = levels, labels, unit
        self.nl = len(levels)
        eps = 0.5 * 10 ** -unit.decimals
        # every unit of the boundary layer is a row, also one without crop (zeros): the table then has as many
        # rows as the boundary layer has units, so it can be compared with it line by line
        rows = [k for k in values if k != OUTSIDE_KEY]
        rows += [k for k in dict.fromkeys(all_keys) if k not in values and k != OUTSIDE_KEY]
        rows.sort(key=row_sort_key)
        self.no_crop, self.left_out, self.left_out_area = [], [], 0.0
        for k in rows:                                       # units that never held crop
            tot = max((sum(values.get(k, {}).get(d, {}).values()) for d in self.dates), default=0.0)
            if tot < eps:
                self.no_crop.append(k)
        if not keep_empty:                                   # the user chose to leave them out
            self.left_out, self.no_crop = self.no_crop, []
            gone = set(self.left_out)
            rows = [k for k in rows if k not in gone]
            self.left_out_area = sum(sum(values.get(k, {}).get(self.dates[-1], {}).values()) for k in self.left_out)
        self.outside = None
        if OUTSIDE_KEY in values:
            mx = max((sum(values[OUTSIDE_KEY].get(d, {}).values()) for d in self.dates), default=0.0)
            if mx > MIN_OUTSIDE:
                self.outside = OUTSIDE_KEY
            else:
                self.left_out_area += sum(values[OUTSIDE_KEY].get(self.dates[-1], {}).values())
        self.keys = rows + ([OUTSIDE_KEY] if self.outside else [])
        self.values = values
        self.other = {r["date"]: [c for c in r["codes"] if c not in (REMAIN, HARVEST)] for r in self.reports}

    def level_cells(self, key, n=None):
        n = self.nl if n is None else n
        if key == OUTSIDE_KEY:
            return [tr("outside")] + [None] * (n - 1)
        return [shown(v) for v in key[:n]]

    def at(self, key, d, code=None):
        by = self.values.get(key, {}).get(d, {})
        return by.get(code, 0.0) if code is not None else sum(by.values())

    shown_dec = None      # decimals shown in the workbook: set when the table is written (see numbers)

    def numbers(self, key):
        """Every number of one row: total, harvested per period, other codes, cumulative harvested.
        With shown_dec set (the workbook's decimals), a period, a total or another class below zero that rounds to
        zero at those decimals is 0 (it would show as '-0.00'); harvested = the sum of the periods and remaining = total - harvested, at least
        0, exactly as the formulas of the workbook compute them."""
        last = self.dates[-1]
        total = self.at(key, last)
        cum = [self.at(key, d, HARVEST) for d in self.dates]
        period = [c - (cum[i - 1] if i else 0.0) for i, c in enumerate(cum)]
        other = {(c, d): self.at(key, d, c) for d in self.dates for c in self.other[d]}
        if self.shown_dec is None:
            return {"total": total, "cum": cum, "period": period, "other": other, "harvested": cum[-1],
                    "remaining": total - cum[-1]}
        half = 0.5 * 10 ** -self.shown_dec
        period = [0.0 if -half < p < 0 else p for p in period]
        other = {c: 0.0 if -half < v < 0 else v for c, v in other.items()}     # (float noise of an overlay)
        total = 0.0 if -half < total < 0 else total
        run, cum = 0.0, []
        for p in period:
            run += p
            cum.append(run)
        return {"total": total, "cum": cum, "period": period, "other": other, "harvested": cum[-1],
                "remaining": max(0.0, total - cum[-1])}

    def header_texts(self, titles):
        last = dmy(self.dates[-1])
        cols = list(titles) + [tr("h_total")]
        code_cols = []
        for d in self.dates:
            cols.append(tr("h_period", d=dmy(d)))
            for c in self.other[d]:
                text = self.labels.get((c, d))
                if text is None:
                    lab = code_label(c, self.labels)
                    text = tr("on_date", name=class_name(lab) or c, d=dmy(d))
                else:
                    name = label_name(text, d)
                    if name is not None:                 # a name given for the code: in the workbook's language
                        text = tr("on_date", name=class_name(name), d=dmy(d))
                code_cols.append({"code": c, "date": d, "col": len(cols) + 1, "header": text})
                cols.append(text)
        cols += [tr("h_harvested", d=last), tr("h_remaining", d=last), tr("h_harvested_pct", d=last),
                 tr("h_remaining_pct", d=last)]
        cols = unique_headers(cols)
        for c in code_cols:
            c["header"] = cols[c["col"] - 1]
        return cols, code_cols

    def row_values(self, nums):
        """The number cells of a row (after the level cells), in column order; % as fractions."""
        out = [nums["total"]]
        for i, d in enumerate(self.dates):
            out.append(nums["period"][i])
            out += [nums["other"][(c, d)] for c in self.other[d]]
        t = nums["total"]
        hp = nums["harvested"] / t if t > 0 else None
        rp = nums["remaining"] / t if t > 0 else None
        return out + [nums["harvested"], nums["remaining"], hp, rp]

    def grouped(self, n):
        """Rows summed to the first n levels: [(level cells, numbers)] in sorted order (outside last)."""
        cache = self.__dict__.setdefault("_grouped", {})
        if n not in cache:
            cache[n] = self._grouped_now(n)
        return list(cache[n])

    def _grouped_now(self, n):
        groups = {}
        for k in self.keys:
            g = OUTSIDE_KEY if k == OUTSIDE_KEY else k[:n]
            nums = self.numbers(k)
            if g not in groups:
                groups[g] = nums
            else:
                a = groups[g]
                groups[g] = {"total": a["total"] + nums["total"],
                             "cum": [x + y for x, y in zip(a["cum"], nums["cum"])],
                             "period": [x + y for x, y in zip(a["period"], nums["period"])],
                             "other": {c: a["other"][c] + nums["other"][c] for c in a["other"]},
                             "harvested": a["harvested"] + nums["harvested"],
                             "remaining": a["remaining"] + nums["remaining"]}
        order = sorted((g for g in groups if g != OUTSIDE_KEY), key=row_sort_key)
        if OUTSIDE_KEY in groups:
            order.append(OUTSIDE_KEY)
        return [(g, groups[g]) for g in order]

    def totals(self):
        z = {"total": 0.0, "cum": [0.0] * len(self.dates), "period": [0.0] * len(self.dates),
             "other": {(c, d): 0.0 for d in self.dates for c in self.other[d]}, "harvested": 0.0, "remaining": 0.0}
        for k in self.keys:
            n = self.numbers(k)
            z["total"] += n["total"]
            z["harvested"] += n["harvested"]
            z["remaining"] += n["remaining"]
            z["cum"] = [x + y for x, y in zip(z["cum"], n["cum"])]
            z["period"] = [x + y for x, y in zip(z["period"], n["period"])]
            for c in z["other"]:
                z["other"][c] += n["other"][c]
        return z


# ---------------------------------------------------------------- workbook helpers
class Fx:
    """A live formula for a cell: `text` is the Excel formula without '=' ({r} = the cell's own row, {r0} / {r1} =
    first / last data row of its table) and `value` is what it gives, computed by the tool. The value is saved as
    the cell's cached result (save_atomic), so every program shows the number at once, also one that does not
    calculate; Excel recalculates the formulas when the file is opened."""
    __slots__ = ("text", "value")

    def __init__(self, text, value):
        self.text, self.value = text, value


def plain(v):
    """The value of a cell: an Fx gives its computed value."""
    return v.value if isinstance(v, Fx) else v


def set_formula(ws, cell, text, value):
    """Make `cell` a formula (text without '=') and remember its value as the cached result."""
    cell.value = "=" + text
    ws.parent.__dict__.setdefault("_cached_values", {}).setdefault(ws.title, {})[cell.coordinate] = value
    return cell


def put(ws, r, c, v, **style):
    """Write one cell; text is always text (a value starting with '=' never becomes a formula); an Fx is a
    formula (see Fx)."""
    if isinstance(v, Fx):
        cell = set_formula(ws, ws.cell(row=r, column=c), v.text, v.value)
    else:
        if isinstance(v, str):
            v = ILLEGAL_CHARACTERS_RE.sub("", v)
        cell = ws.cell(row=r, column=c, value=v)
        if isinstance(v, str):
            cell.data_type = "s"
    for k, val in style.items():
        setattr(cell, k, val)
    return cell


def put_styled(ws, cache, r, c, v, **style):
    """put() for many cells: the style (font, fill, border, number format, alignment) is built once per
    combination and copied into each cell, several times faster than setting its parts cell by cell. The style
    objects come from cached helpers (font, fill, the border constants), so their ids are a safe key."""
    key = tuple((k, val if isinstance(val, str) else id(val)) for k, val in style.items())
    st = cache.get(key)
    if st is None:
        tmp = Cell(ws)
        for k, val in style.items():
            setattr(tmp, k, val)
        st = cache[key] = (tmp._style, tuple(style.values()))      # (the objects are kept alive with the key)
    if isinstance(v, Fx):
        cell = set_formula(ws, ws.cell(row=r, column=c), v.text, v.value)
    else:
        if isinstance(v, str):
            v = ILLEGAL_CHARACTERS_RE.sub("", v)
        cell = ws.cell(row=r, column=c, value=v)
        if isinstance(v, str):
            cell.data_type = "s"
    cell._style = copy.copy(st[0])
    return cell


def font(size=10, bold=False, color=C_INK, italic=False):
    return _font(LANG_FONTS[_VIEW["lang"]], size, bold, color, italic)


@functools.lru_cache(maxsize=None)
def _font(face, size, bold, color, italic):
    return Font(name=face, size=size, bold=bold, color=color, italic=italic)


def face():
    """Typeface of chart texts: Latin and complex-script (Thai) letters."""
    f = LANG_FONTS[_VIEW["lang"]]
    return {"latin": DFont(typeface=f), "cs": DFont(typeface=f)}


@functools.lru_cache(maxsize=None)
def fill(color):
    return PatternFill("solid", start_color=color, end_color=color)


THIN = Side(style="thin", color=C_LINE)
MED = Side(style="medium", color=C_HEAD)
B_BOTTOM_THIN, B_BOTTOM_MED, B_TOP_BOTTOM_MED = Border(bottom=THIN), Border(bottom=MED), Border(top=MED, bottom=MED)


def area_format(unit=None):
    """Number format of an area: AREA_DECIMALS (or the --decimals of the run) decimals, for every unit. Only the
    display: the cell holds the exact value, so sums stay exact."""
    d = _VIEW["dec"]
    f = "#,##0" + ("." + "0" * d if d else "")
    return f"{f};-{f};{f}"


PCT = "0.0%"


def row_formulas(tab, c0):
    """Formulas of a table row whose numbers start at column c0 (1-based; the 'Total Crop Area' column) in the
    order of Table3.row_values: {column: template}. Total harvested = the sum of the period columns, remaining =
    total - harvested, the two % = harvested / total and remaining / total (empty without crop). Only references
    to the same row, so sorting or filtering the rows keeps them right."""
    L = get_column_letter
    T, c, periods = L(c0), c0 + 1, []
    for d in tab.dates:
        periods.append(L(c))
        c += 1 + len(tab.other[d])
    H, R = L(c), L(c + 1)
    return {c: "SUM(" + ",".join(f"{p}{{r}}" for p in periods) + ")",
            c + 1: f"MAX(0,{T}{{r}}-{H}{{r}})",
            c + 2: f'IF({T}{{r}}>0,{H}{{r}}/{T}{{r}},"")',
            c + 3: f'IF({T}{{r}}>0,{R}{{r}}/{T}{{r}},"")'}


def total_formulas(row_fx, first, last):
    """Formulas of the Totals row: SUBTOTAL(9, column) for the area columns first..last (it adds up the rows shown,
    so it follows a filter) and the two % of the totals row itself."""
    out = {c: f"SUBTOTAL(9,{get_column_letter(c)}{{r0}}:{get_column_letter(c)}{{r1}})" for c in range(first, last + 1)}
    pcts = sorted(row_fx)[-2:]
    out.update({c: row_fx[c] for c in pcts})
    return out


def as_fx(template, value, r, r0=None, r1=None):
    """An Fx from a template; a % without a whole (None) gives the empty text, as the formula does."""
    return Fx(template.format(r=r, r0=r0, r1=r1), "" if value is None else value)


def write_table(ws, start_row, header, rows, totals, n_levels, unit, title_line, neg_cols=(), pct_cols=(),
                row_fx=None, tot_fx=None):
    """A styled table: a line above the header, the header, the rows, a Totals row. row_fx / tot_fx = formulas of
    the body rows / the Totals row ({column: template}, see row_formulas); without them every cell is a value.
    Returns (header row, last row, negative cells written)."""
    row_fx, tot_fx = row_fx or {}, (tot_fx or {}) if rows else {}
    put(ws, start_row, 1, title_line, font=font(10, italic=True, color=C_INK2))
    hr = start_row + 1
    for c, h in enumerate(header, 1):
        put(ws, hr, c, h, font=font(10, True, "FFFFFF"), fill=fill(C_HEAD),
            alignment=Alignment(horizontal="left" if c <= n_levels else "center", vertical="center", wrap_text=True),
            border=B_BOTTOM_MED)
    ws.row_dimensions[hr].height = 45
    af = area_format(unit)
    negs = 0
    r = hr
    cache = {}
    f_body, f_neg, fill_neg = font(10), font(10, True, C_NEG_INK), fill(C_NEG_FILL)
    nfs = [None] * n_levels + [PCT if c in pct_cols else af for c in range(n_levels + 1, len(header) + 1)]
    dec = _VIEW["dec"]
    for i, cells in enumerate(rows):
        r += 1
        band = fill(C_BAND) if i % 2 else None
        for c, v in enumerate(cells, 1):
            if c in row_fx:
                v = as_fx(row_fx[c], v, r)
            style = {"font": f_body, "border": B_BOTTOM_THIN}
            if band is not None:
                style["fill"] = band
            nf = nfs[c - 1] if c - 1 < len(nfs) else None
            if c > n_levels:
                style["number_format"] = nf or af
                pv = plain(v)
                if c in neg_cols and isinstance(pv, float) and round(pv, dec) < 0:
                    style["fill"] = fill_neg
                    style["font"] = f_neg
                    negs += 1
            put_styled(ws, cache, r, c, v, **style)
    r += 1
    r0 = hr + 1
    for c, v in enumerate(totals, 1):
        if c in tot_fx:
            v = as_fx(tot_fx[c], v, r, r0, r - 1)
        cell = put(ws, r, c, v, font=font(10, True), fill=fill(C_TOTAL), border=B_TOP_BOTTOM_MED)
        v = plain(v)
        if c > n_levels:
            cell.number_format = PCT if c in pct_cols else af
            if c in neg_cols and isinstance(v, float) and round(v, _VIEW["dec"]) < 0:
                cell.fill = fill(C_NEG_FILL)
                cell.font = font(10, True, C_NEG_INK)
    widths = []
    for c, h in enumerate(header, 1):
        if c <= n_levels:
            longest = max([text_width(x[c - 1]) for x in rows if x[c - 1] is not None] + [text_width(tr("totals")), 8])
            w = min(max(longest + 2, min(text_width(h), 18) + 2), 45)
        else:
            w = 16 if c in pct_cols else 17
        widths.append(w)
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.freeze_panes = ws.cell(row=hr + 1, column=n_levels + 1)
    ws.auto_filter.ref = f"A{hr}:{get_column_letter(len(header))}{r - 1}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{hr}:{hr}"
    ws.sheet_view.showGridLines = False
    return hr, r, negs


def stats_rows(tab, n, titles):
    """(rows, totals row) of a table summed to the first n levels."""
    rows = []
    for g, nums in tab.grouped(n):
        rows.append(tab.level_cells(g, n) + tab.row_values(nums))
    tot = tab.totals()
    trow = [tr("totals")] + [None] * (n - 1) + tab.row_values(tot)
    return rows, trow


def column_roles(tab, n):
    """(1-based) columns holding the harvested-in-period values and the two % columns, for n level columns."""
    neg, c = [], n + 2
    for d in tab.dates:
        neg.append(c)
        c += 1 + len(tab.other[d])
    return set(neg), {c + 2, c + 3}


# ---------------------------------------------------------------- the sheet 'Field data'
DATE_FMT = "dd-mm-yyyy"


def _sum_nums(a, b):
    return {"total": a["total"] + b["total"], "cum": [x + y for x, y in zip(a["cum"], b["cum"])],
            "period": [x + y for x, y in zip(a["period"], b["period"])],
            "other": {c: a["other"][c] + b["other"][c] for c in a["other"]},
            "harvested": a["harvested"] + b["harvested"], "remaining": a["remaining"] + b["remaining"]}


def field_sheet(fs, unit):
    """Header, rows, totals row and column kinds of the sheet 'Field data', and the facts for the result block.
    fs = {'tab' (Table3 of the per-field history), 'id_col', 'columns', 'attrs' {key: values}, 'level_titles'
    (None when the boundary is the field layer itself), 'units' {key: boundary key}, 'survey' {key: area}}."""
    tab = fs["tab"]
    eps = 0.5 * 10 ** -unit.decimals
    lt = fs.get("level_titles") or []
    idc = fs.get("id_cols") or [fs["id_col"]]
    head, _ = tab.header_texts(idc)
    per_report = head[len(idc) + 1:-4]
    header = unique_headers(list(idc) + list(fs["columns"]) + list(lt) + [tr("h_survey"), tr("h_crop_in_field")]
                            + per_report + head[-4:] + [tr("h_status"), tr("h_start"), tr("h_done")])
    n_text = len(idc) + len(fs["columns"]) + len(lt)
    kinds = (["text"] * n_text + ["area"] * (2 + len(per_report) + 2) + ["pct", "pct"]
             + ["status", "date", "date"])
    neg = set()
    c = n_text + 3                                    # 1-based column of the first 'Crop Harvested on'
    for d in tab.dates:
        neg.add(c)
        c += 1 + len(tab.other[d])
    keys = [k for k in tab.keys if k != OUTSIDE_KEY]
    rows, counts = [], {s: 0 for s in STATUSES}
    nd = len(tab.dates)
    total = {"total": 0.0, "cum": [0.0] * nd, "period": [0.0] * nd, "harvested": 0.0, "remaining": 0.0,
             "other": {(c, d): 0.0 for d in tab.dates for c in tab.other[d]}}
    survey_total = 0.0
    no_attr = [None] * len(fs["columns"])
    for k in keys:
        nums = tab.numbers(k)
        total = _sum_nums(total, nums)
        status, start, done = field_status(tab, k, eps) if k not in fs.get("gone", ()) else (ST_GONE, None, None)
        counts[status] += 1
        s = fs["survey"].get(k)
        survey_total += s or 0.0
        unit_key = fs.get("units", {}).get(k)
        levels = ([shown(v) for v in unit_key] if unit_key is not None else [tr("no_value")] * len(lt)) if lt else []
        vals = tab.row_values(nums)
        rows.append([shown(v) for v in k] + list(fs["attrs"].get(k, no_attr)) + levels + [s] + vals
                    + [status, start, done])
    onums = tab.numbers(OUTSIDE_KEY)
    total = _sum_nums(total, onums)
    rows.append([tr("outside_fields")] + [None] * (len(idc) - 1) + no_attr + [None] * len(lt) + [None] + tab.row_values(onums)
                + [None, None, None])
    trow = [tr("totals")] + [None] * (n_text - 1) + [survey_total] + tab.row_values(total) + [None, None, None]
    facts = {"fields": len(keys), "no_crop": counts[ST_NONE], "status": counts, "rows": len(rows),
             "crop_in_fields": total["total"] - onums["total"], "outside": onums["total"],
             "sheet_total": total["total"]}
    return header, rows, trow, kinds, neg, facts


STATUS_KEYS = {ST_NONE: "st_none", ST_NOT: "st_not", ST_BEING: "st_being", ST_DONE: "st_done", ST_GONE: "st_gone"}


def status_text(status):
    """A harvest status as written in the workbook (the tool counts with the English constants)."""
    return tr(STATUS_KEYS[status]) if status in STATUS_KEYS else status


def wb_cache(ws):
    """{cell: value} of the formulas of the sheet ws (their cached results, see Fx)."""
    return ws.parent.__dict__.setdefault("_cached_values", {}).setdefault(ws.title, {})


def write_field_sheet(ws, fs, unit):
    """The sheet 'Field data': note lines, then one table (frozen header and id column, autofilter)."""
    header, rows, trow, kinds, neg, facts = field_sheet(fs, unit)
    tab = fs["tab"]
    last = dmy(tab.dates[-1])
    idc = fs.get("id_cols") or [fs["id_col"]]
    u = unit_text(unit)
    first = (tr("f_line1", u=u, d=last, name=fs["name"], col=fs["id_col"]) if len(idc) == 1 else
             tr("f_line1_two", u=u, d=last, name=fs["name"], cols=tr("and").join(idc), group=idc[0]))
    lines = [first,
             tr("f_line2", none=status_text(ST_NONE), not_=status_text(ST_NOT), being=status_text(ST_BEING),
                done=status_text(ST_DONE)),
             tr("f_line3"),
             tr("f_line4", row=tr("outside_fields"))]
    late = fs.get("late_start")
    if late:
        lines.append(tr("f_late", d=dmy(late["date"]), n=pc.plural(late["n"], "report"), k=late["n"]))
    for i, t in enumerate(lines, 1):
        put(ws, i, 1, t, font=font(10, italic=True, color=C_INK2))
    hr = len(lines) + 1
    white_bold = font(10, True, "FFFFFF")
    head_fill = fill(C_HEAD)
    for c, h in enumerate(header, 1):
        put(ws, hr, c, h, font=white_bold, fill=head_fill, border=B_BOTTOM_MED,
            alignment=Alignment(horizontal="left" if kinds[c - 1] == "text" else "center", vertical="center",
                                wrap_text=True))
    ws.row_dimensions[hr].height = 45
    fmt = {"area": area_format(unit), "pct": PCT, "date": DATE_FMT}
    nd = _VIEW["dec"]
    styles = {}
    c_survey = kinds.index("area") + 1                  # 'Survey Area'; 'Crop Area in Field' is the next column
    row_fx = row_formulas(tab, c_survey + 1)
    tot_fx = total_formulas(row_fx, c_survey, max(row_fx) - 2) if rows else {}
    c_status = kinds.index("status") + 1
    cached = wb_cache(ws)

    def style(number_format, banded, negative):
        """A ready style of a body cell (font, border, fill, number format), built once and copied into every
        cell: about four times faster than setting the parts cell by cell."""
        k = (number_format, banded, negative)
        if k not in styles:
            tmp = Cell(ws)
            tmp.font = font(10, True, C_NEG_INK) if negative else font(10)
            tmp.border = B_BOTTOM_THIN
            if negative:
                tmp.fill = fill(C_NEG_FILL)
            elif banded:
                tmp.fill = fill(C_BAND)
            if number_format:
                tmp.number_format = number_format
            styles[k] = tmp._style
        return copy.copy(styles[k])
    col_fmt = [fmt.get(k) for k in kinds]
    r = hr
    for i, cells in enumerate(rows):
        r += 1
        banded = bool(i % 2)
        for c, v in enumerate(cells, 1):
            nf = col_fmt[c - 1]
            if c in row_fx:                              # a formula (and its value as the cached result)
                cell = ws.cell(row=r, column=c, value="=" + row_fx[c].format(r=r))
                cached[cell.coordinate] = "" if v is None else v
            elif c == c_status and v is not None:
                cell = ws.cell(row=r, column=c, value=status_text(v))
                cell.data_type = "s"
            elif v is None:
                cell = ws.cell(row=r, column=c)
            else:
                if isinstance(v, str):
                    v = ILLEGAL_CHARACTERS_RE.sub("", v)
                cell = ws.cell(row=r, column=c, value=v)
                if isinstance(v, str):
                    cell.data_type = "s"
                elif nf is None and isinstance(v, (dt.date, dt.datetime)):
                    nf = DATE_FMT
            cell._style = style(nf, banded, c in neg and isinstance(v, float) and round(v, nd) < 0)
    r += 1
    for c, v in enumerate(trow, 1):
        if c in tot_fx:
            v = as_fx(tot_fx[c], v, r, hr + 1, r - 1)
        cell = put(ws, r, c, v, font=font(10, True), fill=fill(C_TOTAL), border=B_TOP_BOTTOM_MED)
        if kinds[c - 1] in fmt:
            cell.number_format = fmt[kinds[c - 1]]
    sample = rows[:2000]
    for c, h in enumerate(header, 1):
        k = kinds[c - 1]
        if k == "text":
            longest = max([text_width(x[c - 1]) for x in sample if x[c - 1] is not None]
                          + [text_width(tr("totals")), 8])
            w = min(max(longest + 2, min(text_width(h), 18) + 2), 45)
        else:
            w = {"pct": 16, "status": 22, "date": 13}.get(k, 17)
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.freeze_panes = ws.cell(row=hr + 1, column=1 + len(idc))
    ws.auto_filter.ref = f"A{hr}:{get_column_letter(len(header))}{r - 1}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{hr}:{hr}"
    ws.sheet_view.showGridLines = False
    return dict(facts, header_row=hr, header=header)


# ---------------------------------------------------------------- charts
def chart_text(size=900, bold=False, color=C_INK2):
    cp = CharacterProperties(**face(), sz=size, b=bold, solidFill=color)
    return RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=cp), endParaRPr=cp)])


def style_chart(ch, title, x_title=None, y_title=None):
    ch.title = title
    ch.roundedCorners = False
    ch.style = 2
    ch.title.overlay = False
    ch.title.tx.rich.p[0].pPr = ParagraphProperties(defRPr=CharacterProperties(
        **face(), sz=1100, b=True, solidFill=C_INK))
    ch.graphical_properties = GraphicalProperties(ln=LineProperties(solidFill=C_LINE))
    if ch.legend is not None:
        ch.legend.overlay = False
        ch.legend.position = "b"
        ch.legend.txPr = chart_text()
    if hasattr(ch, "x_axis") and not isinstance(ch, DoughnutChart):
        ch.x_axis.delete = False
        ch.y_axis.delete = False
        ch.x_axis.txPr = chart_text()
        ch.y_axis.txPr = chart_text()
        if ch.y_axis.majorGridlines is not None:
            ch.y_axis.majorGridlines.spPr = GraphicalProperties(ln=LineProperties(solidFill="E6E9ED"))
        if x_title:
            ch.x_axis.title = x_title
            ch.x_axis.title.overlay = False
            ch.x_axis.title.tx.rich.p[0].pPr = ParagraphProperties(defRPr=CharacterProperties(
                **face(), sz=900, b=False, solidFill=C_INK2))
        if y_title:
            ch.y_axis.title = y_title
            ch.y_axis.title.overlay = False
            ch.y_axis.title.tx.rich.p[0].pPr = ParagraphProperties(defRPr=CharacterProperties(
                **face(), sz=900, b=False, solidFill=C_INK2))


def color_series(s, color, line=False):
    if line:
        s.graphicalProperties.line.solidFill = color
        s.graphicalProperties.line.width = 28575
        s.marker.symbol = "circle"
        s.marker.size = 8
        s.marker.graphicalProperties = GraphicalProperties(solidFill=color, ln=LineProperties(solidFill="FFFFFF"))
        s.smooth = False
    else:
        s.graphicalProperties = GraphicalProperties(solidFill=color, ln=LineProperties(solidFill="FFFFFF", w=12700))


def data_labels(fmt, pos=None, pct=False, color=C_INK, bold=False):
    lab = DataLabelList()
    lab.showVal = not pct
    lab.showPercent = pct
    for k in ("showSerName", "showCatName", "showLegendKey", "showLeaderLines"):
        setattr(lab, k, False)
    lab.numFmt = fmt
    if pos:
        lab.position = pos
    lab.txPr = chart_text(800, bold, color)
    return lab


EMU_PX = 9525


def col_px(width):
    """Pixel width of a column of `width` characters (default font, as Excel draws it)."""
    return int(width * 7 + 5)


def place(ws, chart, x_px, row, w_px, h_px, widths):
    """Anchor a chart at x pixels from the left edge of column A and at the top of `row` (1-based)."""
    col, left = 0, 0
    while left + col_px(widths[col]) <= x_px:
        left += col_px(widths[col])
        col += 1
    anchor = OneCellAnchor(_from=AnchorMarker(col=col, colOff=(x_px - left) * EMU_PX, row=row - 1, rowOff=0),
                           ext=XDRPositiveSize2D(w_px * EMU_PX, h_px * EMU_PX))
    chart.anchor = anchor
    chart.width, chart.height = w_px / 37.8, h_px / 37.8
    ws.add_chart(chart)


# ---------------------------------------------------------------- the workbook
def build_workbook(tab, levels, unit, area_crs, meta, report_info, previous_name, pivot=True, fs=None,
                   fvalues=None):
    """The whole workbook (openpyxl Workbook) and facts for the result block. fs = the field sheet (see
    field_sheet) or None: then the workbook is exactly as without a field survey. fvalues = per-field history kept
    in the hidden sheet without writing the field sheet (workbook_from_saved). The language and the decimals of
    areas are meta['language'] ('en' / 'th') and meta['decimals'] (default English, AREA_DECIMALS)."""
    lang = meta.get("language") or "en"
    meta["language"] = lang
    meta["decimals"] = default_decimals(unit) if meta.get("decimals") is None else int(meta["decimals"])
    with workbook_view(lang, meta["decimals"]):
        return _build_workbook(tab, levels, unit, area_crs, meta, report_info, previous_name, pivot, fs, fvalues)


def _build_workbook(tab, levels, unit, area_crs, meta, report_info, previous_name, pivot, fs, fvalues):
    wb = openpyxl.Workbook()
    titles = [lv["title"] for lv in levels]
    last = tab.dates[-1]
    nl = tab.nl
    uname = unit_text(unit)
    facts = {}

    # ---- Stats
    dash = wb.active
    dash.title = sheet_name("sheet_dashboard")
    st = wb.create_sheet(sheet_name("sheet_stats"))
    header, code_cols = tab.header_texts(titles)
    rows, trow = stats_rows(tab, nl, titles)
    neg, pct = column_roles(tab, nl)
    line = tr("stats_line", u=uname, d=dmy(last))
    row_fx = row_formulas(tab, nl + 1)
    tot_fx = total_formulas(row_fx, nl + 1, max(row_fx) - 2)
    hr, last_row, negs = write_table(st, 1, header, rows, trow, nl, unit, line, neg, pct, row_fx, tot_fx)
    facts["negatives"] = negs
    facts["rows"] = len(rows)
    meta["code_columns"] = {"sheet": st.title, "row": hr, "columns": code_cols, "all_headers": header}
    # where the Dashboard and the chart numbers find the table (their formulas read it)
    link = {"sheet": st.title, "r0": hr + 1, "r1": last_row - 1, "nl": nl, "total": nl + 1,
            "harvested": max(row_fx) - 3, "remaining": max(row_fx) - 2, "periods": sorted(neg),
            "ok": exact_safe(tab)}

    # ---- Field data (only with a field survey)
    if fs is not None:
        pc.tick(f"writing the sheet '{FIELD_SHEET}'")
        facts["fields"] = write_field_sheet(wb.create_sheet(sheet_name("sheet_fields")), fs, unit)

    # ---- Pivot
    pv = wb.create_sheet(sheet_name("sheet_pivot"))
    pv.sheet_view.showGridLines = False
    pivot_ref = write_pivot_cells(pv, tab, unit, header)
    if pivot:
        add_pivot(pv, st, tab, header, rows, hr, pivot_ref, wb)
    facts["pivot"] = bool(pivot)

    # ---- Chart data + Dashboard
    cd = wb.create_sheet(sheet_name("sheet_chart"))
    cd.sheet_state = "hidden"            # the charts need their numbers in cells; nobody has to look at them
    res = dashboard_results(tab, titles, unit, area_crs, report_info, previous_name, bool(meta.get("cut_levels")))
    res["link"] = link
    write_dashboard(dash, cd, res)

    write_data_sheet(wb, meta, tab.values, fs["tab"].values if fs is not None else fvalues)
    wb.properties.title = tr("wb_title", d=dmy(last))
    wb.properties.subject = tr("wb_subject", d=dmy(last), u=uname)
    wb.properties.creator = None
    wb.properties.lastModifiedBy = None
    wb.active = 0
    for ws in wb.worksheets:
        ws.sheet_view.tabSelected = ws.title == dash.title
    return wb, facts




PIVOT_TOP = 7                 # sheet row of the pivot's header (rows above it: title and how to read it)
BLANK = "(blank)"             # what Excel shows for an empty level cell


def pivot_tree(tab):
    """Rows of the pivot in compact form, parents first: (depth, level value as in the Stats cell, numbers).
    The value is None where the Stats cell is empty (lower levels of the outside row)."""
    nl = tab.nl
    lookup = [dict(tab.grouped(n)) for n in range(1, nl + 1)]

    def order(g, depth):
        return (g == OUTSIDE_KEY, natural_key(shown(g[depth])) if g != OUTSIDE_KEY else ())

    def walk(prefix, depth, out):
        kids = [g for g in lookup[depth] if depth == 0 or ((g == OUTSIDE_KEY) == (prefix == OUTSIDE_KEY)
                                                           and (g == OUTSIDE_KEY or g[:depth] == prefix))]
        for g in sorted(kids, key=lambda g: order(g, depth)):
            value = (tr("outside") if depth == 0 else None) if g == OUTSIDE_KEY else shown(g[depth])
            out.append((depth, value, lookup[depth][g]))
            if depth + 1 < nl:
                walk(g, depth + 1, out)
        return out
    return walk((), 0, [])


PIVOT_PCT_COLS = 2            # the two % columns at the end of 'Stats' are not fields of the pivot


def pivot_columns(tab, header):
    """(titles of the value columns shown in the pivot, their captions): 'Total Crop Area', every per-date column
    of the Stats sheet, the total harvested and the total remaining crop. The two % columns are left out of the
    pivot: a pivot adds them up, and a sum of percentages is no percentage."""
    cols = header[tab.nl:len(header) - PIVOT_PCT_COLS]
    return cols, [tr("p_sum", h=h) for h in cols]


def write_pivot_cells(pv, tab, unit, header):
    """The Pivot sheet: a title, how to read it, and the cells as Excel shows the pivot (so the sheet reads
    right before Excel refreshes it, and also without the pivot). One row per level-1 unit with its lower
    levels under it; one column per value column of the Stats sheet. Returns (first row, last row, last col)."""
    af = area_format(unit)
    nl = tab.nl
    titles = tab.levels_titles
    cols, captions = pivot_columns(tab, header)
    last = dmy(tab.dates[-1])
    put(pv, 1, 1, tr("p_title", levels=tr("and").join(str(t) for t in titles)), font=font(14, True))
    lines = [tr("p_line1", t1=titles[0]) + (tr("p_line1b", t2=titles[1]) if nl > 1 else "")
             + tr("p_line1c", u=unit_text(unit)),
             tr("p_line2", d=last),
             tr("p_line3", st=sheet_name("sheet_stats")),
             tr("p_line4")]
    for i, text in enumerate(lines):
        put(pv, 2 + i, 1, text, font=font(10, color=C_INK2))
    top = PIVOT_TOP
    caption = " / ".join(str(t) for t in titles)
    put(pv, top, 1, caption, font=font(10, True, "FFFFFF"), fill=fill(C_HEAD),
        alignment=Alignment(vertical="center", wrap_text=True))
    for j, h in enumerate(captions):
        put(pv, top, 2 + j, h, font=font(10, True, "FFFFFF"), fill=fill(C_HEAD),
            alignment=Alignment(horizontal="center", vertical="center", wrap_text=True))
    pv.row_dimensions[top].height = 48
    nv = len(cols)
    r = top
    tree = pivot_tree(tab)
    cache, aligns, band = {}, {}, fill(C_BAND)
    for depth, value, nums in tree:
        r += 1
        parent = depth < nl - 1
        al = aligns.get(depth) or aligns.setdefault(depth, Alignment(indent=depth, horizontal="left"))
        extra = {"fill": band} if parent and nl > 1 else {}
        put_styled(pv, cache, r, 1, tr("blank") if value is None else value, font=font(10, parent), alignment=al,
                   **extra)
        for j, v in enumerate(tab.row_values(nums)[:nv]):
            put_styled(pv, cache, r, 2 + j, v, font=font(10, parent), number_format=af, **extra)
    r += 1
    put(pv, r, 1, tr("p_grand"), font=font(10, True), fill=fill(C_TOTAL), border=Border(top=MED))
    for j, v in enumerate(tab.row_values(tab.totals())[:nv]):
        put(pv, r, 2 + j, v, font=font(10, True), fill=fill(C_TOTAL), border=Border(top=MED), number_format=af)
    longest = max([text_width(t[1]) + 2 * t[0] for t in tree] + [text_width(caption), 14])
    pv.column_dimensions["A"].width = min(longest + 3, 50)
    for j in range(nv):
        pv.column_dimensions[get_column_letter(2 + j)].width = 17
    pv.freeze_panes = pv.cell(row=top + 1, column=2)
    inside = f"B{top + 1}"                       # a selected cell inside the pivot: Excel then shows the field list
    for sel in pv.sheet_view.selection:
        if sel.pane in (None, "bottomRight"):
            sel.activeCell, sel.sqref = inside, inside
    return top, r, 1 + nv


def add_pivot(pv, st, tab, header, rows, hr, pivot_ref, wb):
    """A real pivot table (openpyxl pivot classes) on the table of the sheet `st` ('Stats', header in row `hr`,
    `rows` = its rows without the Totals row): row fields = the level columns (compact form), values = the sum
    of every value column (see pivot_columns), laid out side by side. The cache holds the records and is
    refreshed when Excel opens the file."""
    from openpyxl.pivot.cache import CacheDefinition, CacheField, CacheSource, SharedItems, WorksheetSource
    from openpyxl.pivot.fields import Index, Missing, Number, Text
    from openpyxl.pivot.record import Record, RecordList
    from openpyxl.pivot.table import (DataField, FieldItem, Location, PivotField, PivotTableStyle,
                                      RowColField, RowColItem, TableDefinition)
    nl = tab.nl
    cols, captions = pivot_columns(tab, header)
    nv = len(cols)                                        # value columns shown
    nf = len(header) - PIVOT_PCT_COLS                     # every column of the table but the two % is a field
    fields, idx, as_text = [], [], []
    for j in range(nf):
        vals = [rv[j] for rv in rows]
        if j >= nl:                                       # a value column: numbers, no items
            nums = [v for v in vals if v is not None] or [0.0]
            fields.append(CacheField(name=header[j], numFmtId=0, sharedItems=SharedItems(
                containsSemiMixedTypes=False, containsString=False, containsNumber=True,
                containsBlank=(len(nums) < len(vals)) or None,
                minValue=float(min(nums)), maxValue=float(max(nums)))))
            idx.append(None)
            as_text.append(False)
            continue
        real = [v for v in vals if v is not None]
        blank = len(real) < len(vals)
        text = not real or not all(isinstance(v, int) and not isinstance(v, bool) for v in real)
        if text:
            items = sorted({str(v) for v in real}, key=lambda v: (v == tr("outside"), natural_key(v)))
            si = SharedItems(_fields=[Text(v=v) for v in items] + ([Missing()] if blank else []),
                             containsBlank=blank or None)
        else:
            items = sorted(set(real))
            si = SharedItems(_fields=[Number(v=v) for v in items] + ([Missing()] if blank else []),
                             containsSemiMixedTypes=False, containsString=False, containsNumber=True,
                             containsInteger=True, containsBlank=blank or None,
                             minValue=float(min(items)), maxValue=float(max(items)))
        lookup = {v: i for i, v in enumerate(items)}
        if blank:
            lookup[None] = len(items)
        fields.append(CacheField(name=header[j], numFmtId=0, sharedItems=si))
        idx.append(lookup)
        as_text.append(text)

    def item_of(j, v):
        return idx[j][str(v) if (as_text[j] and v is not None) else v]

    def value(j, v):
        if j < nl:
            return Index(v=item_of(j, v))
        return Missing() if v is None else Number(v=float(v))
    recs = [Record(_fields=[value(j, rv[j]) for j in range(nf)]) for rv in rows]
    src_ref = f"A{hr}:{get_column_letter(nf)}{hr + len(rows)}"
    source = CacheSource(type="worksheet", worksheetSource=WorksheetSource(ref=src_ref, sheet=st.title))
    cache = CacheDefinition(refreshOnLoad=True, createdVersion=6, refreshedVersion=6, minRefreshableVersion=3,
                            recordCount=len(recs), cacheSource=source, cacheFields=fields)
    cache.records = RecordList(r=recs)

    pfields = []
    for j in range(nf):
        if j >= nl + nv:
            pfields.append(PivotField(showAll=False))             # in the field list, not ticked
        elif j >= nl:
            pfields.append(PivotField(dataField=True, showAll=False))
        else:
            items = [FieldItem(x=i) for i in range(len(idx[j]))] + [FieldItem(t="default")]
            pfields.append(PivotField(axis="axisRow", showAll=False, items=items))
    # row items (compact form, subtotals on top): one <i> per pivot row, r = fields shared with the row above
    row_items = [RowColItem(t="data", r=depth, x=[Index(v=item_of(depth, value))])
                 for depth, value, _ in pivot_tree(tab)]
    row_items.append(RowColItem(t="grand", x=[Index(v=0)]))
    col_items = [RowColItem(t="data", i=k, x=[Index(v=k)]) for k in range(nv)]
    first, last_r, last_c = pivot_ref
    loc = Location(ref=f"A{first}:{get_column_letter(last_c)}{last_r}", firstHeaderRow=0, firstDataRow=1,
                   firstDataCol=1)
    fmt = area_format(tab.unit)
    fmt_id = 164 + wb._number_formats.index(fmt) if fmt in wb._number_formats else None
    pt = TableDefinition(name="HarvestPivot", cacheId=1, dataCaption=tr("p_values"), updatedVersion=6,
                         minRefreshableVersion=3, createdVersion=6, useAutoFormatting=True, itemPrintTitles=True,
                         indent=0, outline=True, outlineData=True, multipleFieldFilters=False,
                         applyNumberFormats=False, applyBorderFormats=False, applyFontFormats=False,
                         applyPatternFormats=False, applyAlignmentFormats=False, applyWidthHeightFormats=True,
                         rowHeaderCaption=" / ".join(str(t) for t in tab.levels_titles),
                         grandTotalCaption=tr("p_grand"),
                         location=loc, pivotFields=pfields,
                         rowFields=[RowColField(x=j) for j in range(nl)], rowItems=row_items,
                         colFields=[RowColField(x=-2)] if nv > 1 else [], colItems=col_items,
                         dataFields=[DataField(name=captions[k], fld=nl + k, baseField=0, baseItem=0,
                                               numFmtId=fmt_id) for k in range(nv)],
                         pivotTableStyleInfo=PivotTableStyle(name="PivotStyleMedium4", showRowHeaders=True,
                                                             showColHeaders=True, showRowStripes=False,
                                                             showColStripes=False, showLastColumn=True))
    pt.cache = cache

    def write_rels(archive, manifest, _orig=pt._write_rels):
        _orig(archive, manifest)
        pt.id = None             # no r:id on the root element: the schema does not allow it, Excel never writes it
    pt._write_rels = write_rels
    pv._pivots.append(pt)


def dashboard_results(tab, titles, unit, area_crs, report_info, previous_name, cut=False):
    """The plain results structure the Dashboard is drawn from (numbers in the unit, full precision; no
    geometry, no openpyxl objects). Keys:
      unit            {"text", "header", "decimals", "format"}   (format = Excel number format of areas)
      level_titles    titles of the levels, largest first
      dates           report dates 'DD-MM-YYYY', oldest first
      total, harvested, remaining   whole crop area at the latest date; harvested = cumulative 82
      period          area harvested in each period, one per date
      days            length of each period in days (None for the first report: its start is not known)
      pace            area harvested per day in each period (None where days is None)
      cum_harvested   cumulative harvested at each date;   cum_pct   the same as a fraction of the crop
      by_level1       [(name, harvested, remaining, total)], most remaining crop first; at most 20 rows, the
                      rest summed in one 'Others (n)' row; the outside row, when there is one, is the last
      top_level2      [(label 'level-2 (level-1)', remaining)] the 10 largest remaining, [] with one level
      finest          [(harvested, total)] of every unit of the last level that holds crop (cut = the boundary
                      levels crossed and the rows are pieces: the pieces are added up per last-level name)
      other           area of the codes other than 81 / 82 at the latest date (it is part of `remaining`)
      other_codes     their texts, e.g. ['282']
      report, boundary, previous, projection    texts for the notes
    """
    tot = tab.totals()
    totals_at = [sum(tab.at(k, d) for k in tab.keys) for d in tab.dates]

    def row(name, nums):
        return (name, sum(n["harvested"] for n in nums), sum(n["remaining"] for n in nums),
                sum(n["total"] for n in nums))
    g1 = tab.grouped(1)
    inside = sorted((x for x in g1 if x[0] != OUTSIDE_KEY and x[1]["total"] > 0),       # units with crop only
                    key=lambda x: (-x[1]["remaining"], -x[1]["total"]))
    by1 = [row(str(shown(g[0])), [n]) for g, n in inside[:20]]
    kinds = ["unit"] * len(by1)                 # what each row of by_level1 is: unit, others or outside
    if len(inside) > 20:
        by1.append(row(tr("others", n=len(inside) - 20), [n for _, n in inside[20:]]))
        kinds.append("others")
    for g, n in g1:
        if g == OUTSIDE_KEY:
            by1.append(row(tr("outside"), [n]))
            kinds.append("outside")
    top2, top2_names = [], []
    if tab.nl >= 2:
        g2 = [(g, n) for g, n in tab.grouped(2) if g != OUTSIDE_KEY and n["remaining"] > 0]
        g2.sort(key=lambda x: -x[1]["remaining"])
        top2 = [(f"{shown(g[1])} ({shown(g[0])})", n["remaining"]) for g, n in g2[:10]]
        top2_names = [(shown(g[0]), shown(g[1])) for g, n in g2[:10]]
    finest = [(n["harvested"], n["total"]) for g, n in tab.grouped(tab.nl) if g != OUTSIDE_KEY]
    if cut:
        per = {}
        for g, n in tab.grouped(tab.nl):
            if g != OUTSIDE_KEY and g[-1] is not None:
                h, t = per.get(g[-1], (0.0, 0.0))
                per[g[-1]] = (h + n["harvested"], t + n["total"])
        finest = list(per.values())
    finest = [(h, t) for h, t in finest if t > 0]
    iso = [dt.date.fromisoformat(d) for d in tab.dates]
    days = [None] + [(y - x).days for x, y in zip(iso, iso[1:])]
    pace = [None if not n else v / n for v, n in zip(tot["period"], days)]
    last = tab.dates[-1]
    others = {c: tot["other"][(c, last)] for c in tab.other[last]}
    return {"other": sum(others.values()),
            "other_codes": [class_name(code_label(c, tab.labels)) or c for c, v in others.items() if v > 0],
            "unit": {"text": unit_text(unit), "header": unit.header, "decimals": _VIEW["dec"],
                     "format": area_format(unit), "shown": _VIEW["dec"]},
            "by_level1_kinds": kinds, "top_level2_names": top2_names, "totals_at": totals_at,
            "level_titles": list(titles), "dates": [dmy(d) for d in tab.dates],
            "total": tot["total"], "harvested": tot["harvested"], "remaining": tot["remaining"],
            "period": list(tot["period"]), "days": days, "pace": pace, "cum_harvested": list(tot["cum"]),
            "cum_pct": [c / t if t > 0 else 0.0 for c, t in zip(tot["cum"], totals_at)],
            "by_level1": by1, "top_level2": top2, "finest": finest, "report": report_info["report"],
            "boundary": report_info["boundary"], "previous": previous_name, "projection": pc.crs_label(area_crs)}


def forecast(res):
    """(days still needed, finish date 'DD-MM-YYYY') at the pace of the latest period, or None when it cannot
    be said (one report, no harvest in the latest period, nothing left)."""
    pace = res["pace"][-1]
    eps = 0.5 * 10 ** -res["unit"]["decimals"]
    if pace is None or pace <= 0 or res["remaining"] < eps:
        return None
    need = math.ceil(res["remaining"] / pace)
    d, m, y = (int(x) for x in res["dates"][-1].split("-"))
    return need, dmy((dt.date(y, m, d) + dt.timedelta(days=need)).isoformat())


def level1_kinds(res):
    """What each row of res['by_level1'] is: 'unit', 'others' or 'outside'."""
    return res.get("by_level1_kinds") or [
        "outside" if r[0] == tr("outside") else "others" if r[0].startswith(tr("others_prefix")) else "unit"
        for r in res["by_level1"]]


def key_findings(res):
    """A few plain sentences that say what the numbers mean (drawn on the Dashboard under the tiles)."""
    u = res["unit"]["text"]
    dec = res["unit"]["decimals"]
    shown_dec = res["unit"].get("shown", dec)
    T, H, R = res["total"], res["harvested"], res["remaining"]
    dates, nd = res["dates"], len(res["dates"])
    lvl1 = res["level_titles"][0]

    def ar(v):
        v = 0.0 if abs(v) < 0.5 * 10 ** -shown_dec else v          # never '-0.00'
        return f"{v:,.{shown_dec}f}"

    def pc1(x):
        return f"{x * 100:.1f} %"

    def names(items):
        items = [str(x) if len(str(x)) <= 28 else str(x)[:26] + ".." for x in items]
        return items[0] if len(items) == 1 else ", ".join(items[:-1]) + tr("and") + items[-1]
    out = []
    if T <= 0:
        return [tr("k_no_crop")]
    if R < 0.5 * 10 ** -dec:
        out.append(tr("k_complete", T=ar(T), u=u, d=dates[-1]))
    else:
        out.append(tr("k_progress", p=pc1(H / T), H=ar(H), T=ar(T), R=ar(R), u=u, d=dates[-1]))
    if nd >= 2 and res["pace"][-1] is not None:
        p, n = res["pace"][-1], res["days"][-1]
        text = tr("k_latest", d0=dates[-2], d1=dates[-1], days=n_days(n), v=ar(res["period"][-1]), u=u,
                  pace=f"{p:,.1f}")
        prev = res["pace"][-2] if nd >= 3 else None
        if prev and prev > 0:
            chg = p / prev - 1
            text += (tr("k_same", prev=f"{prev:,.1f}") if abs(chg) < 0.02 else
                     tr("k_faster" if chg > 0 else "k_slower", x=f"{abs(chg) * 100:.0f}", prev=f"{prev:,.1f}"))
        out.append(text + tr("k_end"))
        fc = forecast(res)
        if fc:
            out.append(tr("k_forecast", days=n_days(fc[0]), d=fc[1]))
        elif R >= 0.5 * 10 ** -dec:
            out.append(tr("k_stopped"))
    kinds = level1_kinds(res)
    units = [r for r, k in zip(res["by_level1"], kinds) if k == "unit" and r[3] > 0]
    if len(units) >= 2 and R > 0:
        top = units[:min(3, len(units) - 1)]                       # by_level1 is sorted by remaining crop
        share = sum(r[2] for r in top) / R
        out.append(tr("k_where", names=names([r[0] for r in top]), hold="holds" if len(top) == 1 else "hold",
                      s=f"{share * 100:.0f}", v=ar(sum(r[2] for r in top)), u=u))
        big = [r for r in units if r[3] >= 0.01 * T]
        if len(big) >= 2:
            best = max(big, key=lambda r: r[1] / r[3])
            worst = min(big, key=lambda r: r[1] / r[3])
            if best[0] != worst[0]:
                out.append(tr("k_best", t1=lvl1, a=names([best[0]]), pa=pc1(best[1] / best[3]), b=names([worst[0]]),
                              pb=pc1(worst[1] / worst[3])))
    if len(res["level_titles"]) >= 2 and res["finest"]:
        shares = [h / t for h, t in res["finest"]]
        done = sum(x >= 0.95 for x in shares)
        low = sum(x < 0.5 for x in shares)
        out.append(tr("k_finest", n=len(shares), t=res["level_titles"][-1], done=done,
                      v1="is" if done == 1 else "are", low=low, v2="is" if low == 1 else "are"))
    if res["other"] > 0:
        out.append(tr("k_other", v=ar(res["other"]), u=u, codes=", ".join(res["other_codes"][:3])))
    neg = sum(1 for v in res["period"] if round(v, dec) < 0)
    if neg:
        out.append(tr("k_negative", n=tr("period" if neg == 1 else "periods", n=f"{neg:,}"),
                      st=sheet_name("sheet_stats")))
    return out


def excel_text(v):
    """A cell value as Excel's EXACT sees it, for the values the tool writes: text as it is, a whole number below
    1e15 as its digits; None for anything else (a fraction or a long number: Excel turns it into text its own way)."""
    if isinstance(v, str):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer() and abs(v) < 1e15:
        return str(int(v))
    return None


def exact_safe(tab):
    """True when the units of the first two levels can be found in 'Stats' by their shown names with EXACT: every
    name is text or a whole number below 1e15, and two different units never show the same text (e.g. 'Zone A' and
    'Zone A ', a missing value and a unit named '(no value)', a unit named like the outside row, 1 and '1'). Else
    the chart numbers are written as plain values."""
    if not tab.keys:
        return False
    labels = {t for k in ("outside", "no_value") for t in TEXTS[k]}       # in either language
    for n in range(1, min(2, tab.nl) + 1):
        seen = {}
        for g, _ in tab.grouped(n):
            cells = tab.level_cells(g, n)
            if g == OUTSIDE_KEY:
                cells = cells[:1]
            elif any(isinstance(v, str) and clean_text(v) in labels for v in g[:n]):
                return False
            texts = tuple(excel_text(v) for v in cells)
            if any(t is None for t in texts):
                return False
            if seen.setdefault(texts, g) != g:
                return False
    return True


def stats_refs(res):
    """Absolute references to the columns of the Stats table (rows r0..r1, without the Totals row), from
    res['link'] (written by build_workbook); None without it (then the chart numbers are plain values)."""
    lk = res.get("link")
    if not lk or lk["r1"] < lk["r0"]:
        return None
    sh = quote_sheet(lk["sheet"])

    def col(c):
        L = get_column_letter(c)
        return f"{sh}!${L}${lk['r0']}:${L}${lk['r1']}"
    return {"level": [col(c) for c in range(1, lk["nl"] + 1)], "T": col(lk["total"]), "H": col(lk["harvested"]),
            "R": col(lk["remaining"]), "P": [col(c) for c in lk["periods"]], "exact": lk["ok"]}


def write_chart_data(cd, res):
    """Write the numbers behind the charts on the sheet `cd` ('Chart data') and return the row ranges.

    Layout (1-based rows; one empty row between blocks; the header of a block is the row above its first row):
      row 1      a note line
      block "a"  level-1 title | Harvested | Remaining | Total crop | Harvested % | Share of the remaining crop
                 one row per entry of res['by_level1'] (most remaining crop first)
      block "b"  Report date | Harvested so far % | Harvested in the period | Harvested so far | Days in the
                 period | Harvested per day | Total crop on the date; one row per date (days and per day are empty
                 for the first report)
      block "e"  (2+ levels only) 'level-2 (level-1)' | Remaining | level-1 | level-2: res['top_level2']
    With res['link'] the numbers are formulas on the Stats table (sums of its columns; a unit's numbers are the sum
    of its rows, found by EXACT name, so sorting the table changes nothing); the % are formulas on this sheet.
    Returns {"a": (first, last), "b": ..., "e": ... or None}."""
    af = res["unit"]["format"]
    ref = stats_refs(res)
    st_name = (res.get("link") or {}).get("sheet") or sheet_name("sheet_stats")
    put(cd, 1, 1, tr("cd_note", u=res["unit"]["text"], st=st_name), font=font(10, italic=True, color=C_INK2))
    blocks = {}
    r = 3
    lvl1 = res["level_titles"][0]
    R = res["remaining"]
    put(cd, r, 1, tr("cd_by1", t1=lvl1), font=font(10, True))
    heads = [lvl1, tr("harvested"), tr("remaining"), tr("total_crop"), tr("harvested_pct"), tr("share_remaining")]
    for j, h in enumerate(heads):
        put(cd, r + 1, 1 + j, h, font=font(10, True))
    a0 = r + 2
    n_a = len(res["by_level1"])
    kinds = level1_kinds(res)
    for i, (name, h, rem, t) in enumerate(res["by_level1"]):
        row = a0 + i
        put(cd, row, 1, name, font=font(10), number_format="@")
        vals = [h, rem, t]
        if ref is not None:
            cols = [ref["H"], ref["R"], ref["T"]]
            if kinds[i] == "others":                 # everything minus the other rows of the block
                vals = [Fx(f"SUM({c})-SUM({L}{a0}:{L}{row - 1})"
                           + (f"-SUM({L}{row + 1}:{L}{a0 + n_a - 1})" if i < n_a - 1 else ""), v)
                        for c, L, v in zip(cols, "BCD", vals)]
            elif ref["exact"]:
                vals = [Fx(f"SUMPRODUCT(--EXACT({ref['level'][0]},$A{row}),{c})", v) for c, v in zip(cols, vals)]
        for j, v in enumerate(vals):
            put(cd, row, 2 + j, v, font=font(10), number_format=af)
        hp = h / t if t > 0 else 0.0
        sh = rem / R if R > 0 else 0.0
        if ref is not None:
            hp = Fx(f"IF(D{row}>0,B{row}/D{row},0)", hp)
            sh = Fx(f"IF(SUM({ref['R']})>0,C{row}/SUM({ref['R']}),0)", sh)
        put(cd, row, 5, hp, font=font(10), number_format=PCT)
        put(cd, row, 6, sh, font=font(10), number_format=PCT)
    blocks["a"] = (a0, a0 + n_a - 1)
    r = blocks["a"][1] + 2
    nd = len(res["dates"])
    put(cd, r, 1, tr("cd_dates"), font=font(10, True))
    heads = [tr("c_report_date"), tr("cd_so_far_pct"), tr("cd_in_period"), tr("cd_so_far"), tr("cd_days"),
             tr("cd_per_day"), tr("cd_total_at")]
    for j, h in enumerate(heads):
        put(cd, r + 1, 1 + j, h, font=font(10, True))
    tot_at = res.get("totals_at") or [None] * nd
    for i in range(nd):
        row = r + 2 + i
        period, cum, t_at, pct = res["period"][i], res["cum_harvested"][i], tot_at[i], res["cum_pct"][i]
        if ref is not None:
            period = Fx(f"SUM({ref['P'][i]})", period)
            cum = Fx(f"C{row}" if i == 0 else f"D{row - 1}+C{row}", cum)
            if i == nd - 1:
                t_at = Fx(f"SUM({ref['T']})", t_at)
            pct = Fx(f"IF(G{row}>0,D{row}/G{row},0)", pct)
        put(cd, row, 1, res["dates"][i], font=font(10), number_format="@")
        put(cd, row, 2, pct, font=font(10), number_format=PCT)
        put(cd, row, 3, period, font=font(10), number_format=af)
        put(cd, row, 4, cum, font=font(10), number_format=af)
        if t_at is not None:
            put(cd, row, 7, t_at, font=font(10), number_format=af)
        if res["days"][i]:
            put(cd, row, 5, res["days"][i], font=font(10), number_format="0")
            pace = res["pace"][i]
            put(cd, row, 6, Fx(f"IF(E{row}>0,C{row}/E{row},\"\")", pace) if ref is not None else pace,
                font=font(10), number_format="#,##0.0")
    blocks["b"] = (r + 2, r + 1 + nd)
    r = blocks["b"][1] + 2
    blocks["e"] = None
    if len(res["level_titles"]) >= 2 and res["top_level2"]:
        t2 = res["level_titles"][1]
        put(cd, r, 1, tr("cd_top", n=len(res["top_level2"]), t2=t2), font=font(10, True))
        put(cd, r + 1, 1, tr("cd_top_head", t2=t2, t1=lvl1), font=font(10, True))
        put(cd, r + 1, 2, tr("remaining"), font=font(10, True))
        names2 = res.get("top_level2_names") or []
        use = ref is not None and ref["exact"] and len(names2) == len(res["top_level2"])
        if use:
            put(cd, r + 1, 3, lvl1, font=font(10, True))
            put(cd, r + 1, 4, t2, font=font(10, True))
        for i, (label, v) in enumerate(res["top_level2"]):
            row = r + 2 + i
            put(cd, row, 1, label, font=font(10), number_format="@")
            if use:
                put(cd, row, 3, names2[i][0], font=font(10))
                put(cd, row, 4, names2[i][1], font=font(10))
                v = Fx(f"SUMPRODUCT(EXACT({ref['level'][0]},$C{row})*EXACT({ref['level'][1]},$D{row}),{ref['R']})",
                       v)
            put(cd, row, 2, v, font=font(10), number_format=af)
        blocks["e"] = (r + 2, r + 1 + len(res["top_level2"]))
    cd.column_dimensions["A"].width = 40
    for col in "BCDEFG":
        cd.column_dimensions[col].width = 24
    cd.sheet_view.showGridLines = False
    return blocks


def text_categories(chart, ref):
    """Category labels read as text (strRef), as Excel writes them for text cells."""
    from openpyxl.chart.data_source import AxDataSource, StrRef
    for s in chart.series:
        s.cat = AxDataSource(strRef=StrRef(f=ref))


def cat_ref(cd, first, last, col=1):
    return f"{quote_sheet(cd.title)}!${get_column_letter(col)}${first}:${get_column_letter(col)}${last}"


def quote_sheet(name):
    return "'" + name.replace("'", "''") + "'"


DASH_WIDTHS = [2, 29, 2, 29, 2, 29, 2, 29, 2, 29, 2]      # A..K: five wide columns with narrow gaps


def _bar(cd, first, last, cols, title, value_title, colors, horizontal=True, stacked=False):
    """A bar / column chart of the columns `cols` (header in the row above `first`), categories in column A."""
    ch = BarChart()
    ch.type = "bar" if horizontal else "col"
    ch.gapWidth = 55 if horizontal else 80
    if stacked:
        ch.grouping, ch.overlap = "stacked", 100
    for col in cols:
        ch.add_data(Reference(cd, min_col=col, min_row=first - 1, max_row=last), titles_from_data=True)
    text_categories(ch, cat_ref(cd, first, last))
    style_chart(ch, title, None, value_title)
    for s, colr in zip(ch.series, colors):
        color_series(s, colr)
    if horizontal:
        ch.x_axis.scaling.orientation = "maxMin"        # first row at the top
        ch.y_axis.crosses = "max"                       # value axis stays at the bottom
    if len(cols) == 1:
        ch.legend = None
    return ch


def _x_title(ch, text):
    ch.x_axis.title = text
    ch.x_axis.title.overlay = False
    ch.x_axis.title.tx.rich.p[0].pPr = ParagraphProperties(defRPr=CharacterProperties(
        **face(), sz=900, b=False, solidFill=C_INK2))


def write_dashboard(dash, cd, res):
    """Draw the Dashboard sheet `dash` from the plain results `res` (see dashboard_results). Top to bottom:
      a title band; five tiles (crop, harvested, remaining, pace, estimated finish); 'Key findings' in plain
      sentences (key_findings); the charts, two per row; a table per level-1 unit; notes.
    Each chart answers one question (native, editable; numbers on the sheet `cd`, see write_chart_data):
      progress   how far is the harvest?      line, share of the crop harvested    block b, column B  (2+ reports)
      pace       is it speeding up?           columns, area harvested per day      block b, column F  (2+ reports)
      area       where is the crop left?      stacked bars per level-1 unit        block a, columns B:C
      top        which level-2 units first?   bars, most remaining crop            block e, column B  (2+ levels)
    No computation of areas happens here: every number comes from `res`."""
    blocks = write_chart_data(cd, res)
    af = res["unit"]["format"]
    utext = res["unit"]["text"]
    dates = res["dates"]
    nd, last = len(dates), dates[-1]
    T, H, R = res["total"], res["harvested"], res["remaining"]
    lvl1 = res["level_titles"][0]
    widths = DASH_WIDTHS
    ncol = len(widths)
    wide = [2, 4, 6, 8, 10]                                 # the five wide columns (B, D, F, H, J)

    dash.sheet_view.showGridLines = False
    for i, w in enumerate(widths, 1):
        dash.column_dimensions[get_column_letter(i)].width = w

    # ---- title band
    for r, h in ((1, 8), (2, 32), (3, 18), (4, 8)):
        dash.row_dimensions[r].height = h
        for c in range(1, ncol + 1):
            dash.cell(row=r, column=c).fill = fill(C_HEAD)
    put(dash, 2, 2, tr("d_title"), font=font(20, True, "FFFFFF"), fill=fill(C_HEAD),
        alignment=Alignment(vertical="center"))
    span = tr("d_span_n", n=nd, d0=dates[0], d1=last) if nd > 1 else tr("d_span_1")
    put(dash, 3, 2, tr("d_band", d=last, u=utext, span=span), font=font(10, color="DDE3D5"),
        fill=fill(C_HEAD), alignment=Alignment(vertical="center"))
    dash.row_dimensions[5].height = 10

    # ---- tiles
    hp = H / T if T > 0 else 0.0
    rp = R / T if T > 0 else 0.0
    fc = forecast(res)
    done = R < 0.5 * 10 ** -res["unit"]["decimals"]
    ref = stats_refs(res)
    share_fmt = '0.0" "%"' + tr("t_of_crop").replace('"', "") + '"'      # 0.467 -> '46.7 % of the crop'
    if ref is not None:                  # the tiles read the Stats table; B7 / D7 / F7 = crop / harvested / remaining
        T, H, R = Fx(f"SUM({ref['T']})", T), Fx(f"SUM({ref['H']})", H), Fx(f"SUM({ref['R']})", R)
        hp, rp = Fx("IF(B7>0,D7/B7,0)", hp), Fx("IF(B7>0,F7/B7,0)", rp)
    tiles = [(tr("t_total"), T, af, utext, C_INK2),
             (tr("t_harvested"), H, af, hp, C_HARVEST),
             (tr("t_remaining"), R, af, rp, C_REMAIN)]
    if nd > 1 and res["pace"][-1] is not None:
        pace = Fx(f"{quote_sheet(cd.title)}!F{blocks['b'][1]}", res["pace"][-1]) if ref is not None else res["pace"][-1]
        tiles.append((tr("t_pace_latest"), pace, "#,##0.0", tr("t_per_day", u=utext, days=n_days(res["days"][-1])),
                      C_HARVEST))
    else:
        tiles.append((tr("t_pace"), "-", "@", tr("t_second"), C_INK2))
    if done:
        tiles.append((tr("t_finish"), tr("t_complete"), "@", tr("t_nothing_left"), C_REMAIN))
    elif fc:
        tiles.append((tr("t_finish"), fc[1], "@", tr("t_about", days=n_days(fc[0])), C_REMAIN))
    else:
        tiles.append((tr("t_finish"), "-", "@", tr("t_second") if nd < 2 else tr("t_no_harvest"), C_INK2))
    for (label, val, fmt, sub, accent), c in zip(tiles, wide):      # shrink_to_fit: no text leaves its tile
        put(dash, 6, c, label, font=font(8, True, C_INK2), fill=fill(C_TILE),
            border=Border(top=Side(style="thick", color=accent)),
            alignment=Alignment(horizontal="left", vertical="center", shrink_to_fit=True))
        put(dash, 7, c, val, font=font(18, True, C_INK), fill=fill(C_TILE), number_format=fmt,
            alignment=Alignment(horizontal="left", vertical="center", shrink_to_fit=True))
        sub_cell = put(dash, 8, c, sub, font=font(9, True, accent), fill=fill(C_TILE), border=Border(bottom=THIN),
                       alignment=Alignment(horizontal="left", vertical="center", shrink_to_fit=True))
        if not isinstance(sub, str):                  # a share of the crop: a number shown as '46.7 % of the crop'
            sub_cell.number_format = share_fmt
    T, H, R = plain(T), plain(H), plain(R)
    dash.row_dimensions[6].height = 20
    dash.row_dimensions[7].height = 32
    dash.row_dimensions[8].height = 20
    dash.row_dimensions[9].height = 12

    # ---- key findings
    row = 10
    put(dash, row, 2, tr("key_findings"), font=font(12, True, C_INK))
    for text in key_findings(res):
        row += 1
        put(dash, row, 2, "-  " + text, font=font(10, color=C_INK))
        dash.row_dimensions[row].height = 17
    row += 2

    # ---- charts
    a0, a1 = blocks["a"]
    b0, b1 = blocks["b"]
    if a1 > a0 and level1_kinds(res)[-1] == "outside" and res["by_level1"][-1][3] < 0.001 * T:
        a1 -= 1                 # a trace of crop outside the boundary: in the table below, not in the charts
    n1 = a1 - a0 + 1
    h_std = 310
    charts = []
    if nd >= 2:
        ln = LineChart()
        ln.add_data(Reference(cd, min_col=2, min_row=b0 - 1, max_row=b1), titles_from_data=True)
        text_categories(ln, cat_ref(cd, b0, b1))
        style_chart(ln, tr("c_progress"), tr("c_report_date"), None)
        color_series(ln.series[0], C_HARVEST, line=True)
        ln.legend = None
        ln.y_axis.number_format = "0%"
        ln.y_axis.scaling.min = 0
        ln.y_axis.scaling.max = 1
        ln.y_axis.majorUnit = 0.2
        if nd <= 12:
            ln.series[0].dLbls = data_labels("0.0%", "t", bold=True)
        charts.append((ln, h_std))
        cc = _bar(cd, b0 + 1, b1, [6], tr("c_pace", U=utext.capitalize(), u=utext), None, [C_HARVEST],
                  horizontal=False)
        cc.series[0].tx = None                               # one series: the title says what it is
        _x_title(cc, tr("c_period_end"))
        cc.y_axis.number_format = "#,##0"
        if nd <= 13:
            cc.series[0].dLbls = data_labels("#,##0.0", "outEnd", bold=True)
        charts.append((cc, h_std))
    h_low = max(h_std, 110 + 26 * n1)
    if blocks["e"]:
        e0, e1 = blocks["e"]
        n_e = e1 - e0 + 1
        h_low = max(h_low, 110 + 26 * n_e)
    ar = _bar(cd, a0, a1, [2, 3], tr("c_area", t1=lvl1, u=utext), None, [C_HARVEST, C_REMAIN], stacked=True)
    ar.y_axis.number_format = "#,##0"
    charts.append((ar, h_low))
    if blocks["e"]:
        tb = _bar(cd, e0, e1, [2], tr("c_top", t2=res["level_titles"][1], u=utext), None, [C_REMAIN])
        tb.y_axis.number_format = "#,##0"
        tb.series[0].dLbls = data_labels("#,##0", "outEnd", bold=True)
        charts.append((tb, h_low))

    left_x, gap = col_px(widths[0]), 20
    full = sum(col_px(w) for w in widths[1:10])             # columns B..J
    cw = (full - gap) // 2
    for i in range(0, len(charts), 2):
        pair = charts[i:i + 2]
        h = max(x[1] for x in pair)
        for j, (ch, _) in enumerate(pair):
            place(dash, ch, left_x + j * (cw + gap), row, cw if len(pair) == 2 else full, h, widths)
        row += h // 20 + 2
    if nd < 2:
        put(dash, row, 2, tr("d_second"),
            font=font(9, italic=True, color=C_INK2))
        row += 2

    # ---- table per level-1 unit
    put(dash, row, 2, tr("d_table", t1=lvl1), font=font(12, True, C_INK))
    row += 1
    heads = [lvl1, tr("d_total_crop", u=utext), tr("d_remaining", u=utext), tr("harvested_pct"), tr("share_remaining")]
    for c in range(2, 11):
        dash.cell(row=row, column=c).fill = fill(C_HEAD)
    for h, c in zip(heads, wide):
        put(dash, row, c, h, font=font(10, True, "FFFFFF"), fill=fill(C_HEAD),
            alignment=Alignment(horizontal="left" if c == 2 else "right", vertical="center", shrink_to_fit=True))
    dash.row_dimensions[row].height = 22
    first = row + 1
    lines = [(n, t, h, rem) for n, h, rem, t in res["by_level1"]] + [(tr("totals"), T, H, R)]
    for i, (name, t, h, rem) in enumerate(lines):
        row += 1
        is_tot = i == len(lines) - 1
        bg = fill(C_TOTAL) if is_tot else (fill(C_BAND) if i % 2 else None)
        edge = Border(top=MED, bottom=MED) if is_tot else Border(bottom=THIN)
        for c in range(2, 11):
            cell = dash.cell(row=row, column=c)
            cell.border = edge
            if bg is not None:
                cell.fill = bg
        hp_, sh_ = h / t if t > 0 else 0.0, rem / R if R > 0 else 0.0
        if ref is not None:                  # the rows read 'Chart data' (block a, same order); Totals read the tiles
            cdr = quote_sheet(cd.title)
            ar_ = a0 + i
            t, rem, hp_, sh_ = ((Fx("B7", t), Fx("F7", rem), Fx("IF(B7>0,D7/B7,0)", hp_), Fx("IF(F7>0,F7/F7,0)", sh_))
                                if is_tot else
                                (Fx(f"{cdr}!D{ar_}", t), Fx(f"{cdr}!C{ar_}", rem), Fx(f"{cdr}!E{ar_}", hp_),
                                 Fx(f"{cdr}!F{ar_}", sh_)))
        put(dash, row, 2, name, font=font(10, is_tot))
        put(dash, row, 4, t, font=font(10, is_tot), number_format=af)
        put(dash, row, 6, rem, font=font(10, is_tot), number_format=af)
        put(dash, row, 8, hp_, font=font(10, True), number_format=PCT)
        put(dash, row, 10, sh_, font=font(10, True), number_format=PCT)
    dash.conditional_formatting.add(
        f"H{first}:H{row}", DataBarRule(start_type="num", start_value=0, end_type="num", end_value=1,
                                        color=C_HARVEST, showValue=True))
    if row - 1 >= first:
        dash.conditional_formatting.add(
            f"J{first}:J{row - 1}", DataBarRule(start_type="num", start_value=0, end_type="num", end_value=1,
                                                color="8A9440", showValue=True))
    row += 2

    # ---- notes
    notes = [tr("n_files", r=res["report"], b=res["boundary"])
             + (tr("n_previous", p=res["previous"]) if res["previous"] else ""),
             tr("n_projection", p=res["projection"], l=" > ".join(str(t) for t in res["level_titles"])),
             tr("n_rules"),
             tr("n_sheets", cd=cd.title, st=(res.get("link") or {}).get("sheet") or sheet_name("sheet_stats"))]
    for text in notes:
        put(dash, row, 2, text, font=font(9, italic=True, color=C_INK2))
        row += 1
    dash.print_area = f"A1:{get_column_letter(ncol)}{row}"
    dash.page_setup.orientation = "portrait"
    dash.page_setup.fitToWidth = 1
    dash.page_setup.fitToHeight = 0
    dash.sheet_properties.pageSetUpPr.fitToPage = True
    return blocks


def workbook_from_saved(src, pivot=True):
    """Rebuild the whole workbook from the hidden data of a workbook this tool wrote (no overlay, seconds).
    Returns (workbook, facts). For quick work on the layout: save the result under another name. The sheet
    'Field data' is not rebuilt (it needs the field survey layer); its numbers stay in the hidden sheet."""
    meta, values, read_lab, fvalues = read_previous_all(src)
    unit = pc.get_unit(meta["unit"])
    labels = merge_labels(meta.get("labels"), read_lab)
    tab = Table3(values, meta["reports"], meta["levels"], labels, unit)
    tab.levels_titles = [lv["title"] for lv in meta["levels"]]
    tab.shown_dec = default_decimals(unit) if meta.get("decimals") is None else int(meta["decimals"])
    last = max(meta["reports"], key=lambda r: r["date"])
    info = {"report": (last.get("file") or {}).get("name", "?"), "boundary": (meta.get("boundary") or {}).get("name", "?")}
    meta = dict(meta)
    for k in ("rows", "checksum", "field_rows"):
        meta.pop(k, None)
    return build_workbook(tab, meta["levels"], unit, pyproj.CRS(meta["crs"]), meta, info, None, pivot,
                          fvalues=fvalues)


# ---------------------------------------------------------------- output
def excel_lock(out):
    """A reason why the output cannot be written now (open in Excel), else None."""
    out = Path(out)
    owner = out.with_name("~$" + out.name)
    if owner.exists():
        return f"{owner.name} exists next to it, so Excel has it open"
    if out.exists():
        try:
            with open(out, "r+b"):
                pass
        except OSError as e:
            return str(e.strerror or e)
    return None


_FORMULA_CELL = re.compile(rb'<c r="([A-Z]{1,3}[0-9]{1,7})"([^>]*)><f>([^<]*)</f><v\s*(?:/>|></v>)</c>')


def _sheet_paths(z):
    """{sheet name: path of its XML part} of a saved workbook."""
    import xml.etree.ElementTree as ET
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
          "p": "http://schemas.openxmlformats.org/package/2006/relationships"}
    rels = {x.get("Id"): x.get("Target") for x in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            .findall("p:Relationship", ns)}
    out = {}
    for s in ET.fromstring(z.read("xl/workbook.xml")).find("m:sheets", ns).findall("m:sheet", ns):
        t = rels.get(s.get(f"{{{ns['r']}}}id"), "")
        out[s.get("name")] = t.lstrip("/") if t.startswith("/") else "xl/" + t
    return out


def fill_cached(path, cache):
    """Write the value of every formula cell as its cached result into the saved file `path` (openpyxl saves
    formulas without one). Excel still recalculates on opening (fullCalcOnLoad); programs that show the saved
    results (viewers, previews, openpyxl with data_only=True) show the numbers too. cache = {sheet: {cell: value}};
    a number is saved as a number, a text (the empty text of a % without crop) as a text result."""
    if not cache:
        return
    tmp = Path(str(path) + ".cache")
    try:
        _fill_cached(path, cache, tmp)
    finally:
        if tmp.exists():
            tmp.unlink()


def _fill_cached(path, cache, tmp):
    with zipfile.ZipFile(path) as zin:
        paths = _sheet_paths(zin)
        parts = {paths[s]: vals for s, vals in cache.items() if s in paths and vals}
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                vals = parts.get(item.filename)
                if vals:
                    def one(m, vals=vals):
                        v = vals.get(m.group(1).decode("ascii"))
                        if v is None:
                            return m.group(0)
                        attrs = re.sub(rb'\st="[^"]*"', b"", m.group(2))
                        if isinstance(v, str):
                            text = v.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                            return (b'<c r="' + m.group(1) + b'"' + attrs + b' t="str"><f>' + m.group(3) + b"</f><v>"
                                    + text.encode("utf-8") + b"</v></c>")
                        if isinstance(v, float) and not math.isfinite(v):
                            return m.group(0)
                        num = repr(float(v)) if isinstance(v, float) else str(int(v))
                        return (b'<c r="' + m.group(1) + b'"' + attrs + b"><f>" + m.group(3) + b"</f><v>"
                                + num.encode("ascii") + b"</v></c>")
                    data = _FORMULA_CELL.sub(one, data)
                zout.writestr(item, data)
    os.replace(tmp, path)


def temp_path(out, pid=None):
    """The hidden temporary file a workbook is saved to before it replaces `out` (same folder)."""
    out = Path(out)
    return out.with_name(f".{out.stem}.tmp{os.getpid() if pid is None else pid}.xlsx")


def remove_temp(tmp):
    """Delete a temporary workbook of this run and the work file of fill_cached, if they are there."""
    for p in (Path(tmp), Path(str(tmp) + ".cache")):
        try:
            p.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def save_temp(wb, tmp):
    """Save the workbook complete (formula results filled in, package tested) to the temporary file tmp."""
    try:
        wb.save(str(tmp))
        fill_cached(tmp, getattr(wb, "_cached_values", None))
        with zipfile.ZipFile(tmp) as z:                  # the saved file is a complete package
            bad = z.testzip()
            if bad:
                raise UserError(f"the saved workbook is damaged ({bad}); nothing was replaced")
    except BaseException:
        remove_temp(tmp)
        raise


def swap_in(tmp, out):
    """Move the saved temporary file into place. If the target cannot be replaced (open in Excel), the new file
    is kept under another name and that name is returned with a note."""
    out = Path(out)
    try:
        try:
            os.replace(tmp, out)
            return out, None
        except OSError as e:
            alt = out.with_name(out.stem + "_new_" + time.strftime("%Y%m%d_%H%M%S") + out.suffix)
            os.replace(tmp, alt)
            return alt, (f"could not replace {out.name} ({e.strerror or e}); is it open in Excel? The old file is "
                         f"unchanged and the new workbook is saved as {alt}")
    finally:
        remove_temp(tmp)


def save_atomic(wb, out):
    """Save under a temporary name in the same folder, then replace the target (save_temp, swap_in). Formula
    cells get their values as cached results (fill_cached)."""
    tmp = temp_path(out)
    save_temp(wb, tmp)
    return swap_in(tmp, out)


def made_by_this_tool(p):
    """True when an existing .xlsx holds the hidden data sheet of this tool."""
    try:
        with zipfile.ZipFile(p) as z:
            return DATA_SHEET in z.read("xl/workbook.xml").decode("utf-8", "replace")
    except Exception:
        return False


# ---------------------------------------------------------------- last-run record
def save_last_run(info):
    pc.save_record(__file__, "stats", HOME_DIR, info)


def load_last_run():
    d = pc.load_record(__file__, "stats", HOME_DIR)
    return d if d and d.get("boundary") and d.get("report") and d.get("out") else None


# ---------------------------------------------------------------- run
def resolve_class_field(report, class_field=None):
    names = [str(n) for n in pc.vector_info(report).get("fields", [])]
    if class_field:
        if class_field in names:
            return class_field
        low = [n for n in names if n.casefold() == class_field.casefold()]
        if len(low) == 1:
            return low[0]
        raise UserError(f"the report {Path(report).name} has no field '{class_field}'; its fields: "
                        + (", ".join(names) or "none"))
    low = [n for n in names if n.casefold() == "predicted"]
    if len(low) == 1:
        return low[0]
    raise UserError(f"the report {Path(report).name} has no field 'predicted'; choose the class field with "
                    f"--class-field (its fields: {', '.join(names) or 'none'})")


def check_levels(levels, boundary):
    names = [str(n) for n in pc.vector_info(boundary).get("fields", [])]
    if not levels:
        raise UserError("choose at least one level field")
    seen = set()
    for lv in levels:
        f = lv["field"]
        if f not in names:
            raise UserError(f"the boundary layer {Path(boundary).name} has no field '{f}'; its fields: "
                            + ", ".join(names))
        if f in seen:
            raise UserError(f"the field '{f}' is chosen twice; every level needs its own field")
        seen.add(f)
    return levels


def crs_text(crs):
    return f"EPSG:{crs.to_epsg()}" if crs.to_epsg() else crs.to_wkt()


def check_previous(meta, levels, unit, area_crs, date, boundary):
    """The previous workbook must match: the same level fields, unit and projection; a new, later date."""
    notes = []
    pf = [x["field"] for x in meta["levels"]]
    nf = [x["field"] for x in levels]
    if pf != nf:
        raise UserError(f"the previous workbook has the level fields {', '.join(pf)} but this run uses "
                        f"{', '.join(nf)}. The levels must stay the same for the whole season (same fields, same "
                        f"order); choose those fields or start a new season without a previous workbook.")
    pu = pc.get_unit(meta["unit"])
    if pu.key != unit.key:
        raise UserError(f"the previous workbook is in {pu.text}, this run in {unit.text}. The unit must stay the "
                        f"same for the whole season, because the history is not recomputed; use {pu.text}.")
    pcrs = pyproj.CRS(meta["crs"])
    if pcrs != area_crs:
        raise UserError(f"the previous workbook used {pc.crs_label(pcrs)} for areas, this run {pc.crs_label(area_crs)}. "
                        f"The projection must stay the same for the whole season, because the history is not "
                        f"recomputed; use {pc.crs_label(pcrs)}.")
    dates = [r["date"] for r in meta["reports"]]
    if date in dates:
        k = dates.index(date)
        before = (f"the workbook of the report of {dmy(dates[k - 1])}" if k > 0
                  else "no previous workbook (this date was the first report)")
        raise UserError(f"the previous workbook already contains the report of {dmy(date)}. To make this report's "
                        f"workbook again, give {before}.")
    if date < max(dates):
        raise UserError(f"the report date {dmy(date)} is earlier than the last report in the previous workbook "
                        f"({dmy(max(dates))}). Reports must be added in date order.")
    pb = (meta.get("boundary") or {}).get("name")
    if pb and pb != Path(boundary).name:
        notes.append(f"the previous workbook was made with the boundary file {pb}; this run uses "
                     f"{Path(boundary).name} (the level fields are the same).")
    return notes


KIND_TOL = 0.0005            # a report "equals" a previous area when it is within 0.05 % of the crop
KINDS = ("cumulative", "incremental")


def detect_kind(now_tot, prev_tot, prev_harv, eps):
    """Is the new report cumulative or incremental? Returns (kind, sure, facts).

    cumulative   it covers the WHOLE crop again; its class 82 is everything harvested so far
    incremental  it covers only the cane that was still remaining in the report before; its class 82 is only
                 what was harvested since then (this is what the post-processing gives when the previous
                 remaining-cane layer is used as L1)
    now_tot, prev_tot, prev_harv = {row: area}: the area of the new report, and the crop and the harvested area of
    the report before, per row of the table. The decision is taken ROW BY ROW, so that fields added to or removed
    from the crop elsewhere do not move it: a row where something was harvested before now holds either its whole
    crop again (cumulative) or only what was remaining (incremental). Each such row votes with its harvested area.
    `sure` is True when the rows agree: no row votes for the other kind and at least half of that area fits (the
    rest are rows whose crop was edited), or at least 90 % fits when some rows vote for the other kind; also when
    nothing was harvested before (then both kinds give the same numbers). facts = the harvested area that fits each kind / neither."""
    cum = inc = neither = 0.0
    for k, pt in prev_tot.items():
        ph = prev_harv.get(k, 0.0)
        tol = max(KIND_TOL * pt, TOTAL_TOL_ABS, eps)
        if ph <= tol:
            continue                                     # this row cannot tell the kinds apart
        now = now_tot.get(k, 0.0)
        fits_cum, fits_inc = abs(now - pt) <= tol, abs(now - (pt - ph)) <= tol
        if fits_cum and not fits_inc:
            cum += ph
        elif fits_inc and not fits_cum:
            inc += ph
        else:
            neither += ph
    facts = {"fits_cumulative": cum, "fits_incremental": inc, "fits_neither": neither}
    told = cum + inc + neither
    if told <= 0:                                        # nothing harvested before: no difference between the kinds
        return "cumulative", True, facts
    if cum == inc:                                       # no row fits (or a tie): the nearer grand total, unsure
        T, H, N = sum(prev_tot.values()), sum(prev_harv.values()), sum(now_tot.values())
        return ("cumulative" if abs(N - T) <= abs(N - (T - H)) else "incremental"), False, facts
    kind = "incremental" if inc > cum else "cumulative"
    if min(cum, inc) == 0:        # no row speaks for the other kind: sure when half of the harvested area agrees
        return kind, max(cum, inc) >= 0.5 * told, facts          # (the rest are rows whose crop was edited)
    return kind, max(cum, inc) >= 0.9 * told, facts


def setup_fields(fields, fields_layer, field_id, field_columns, prev_meta, boundary_file, report, rcrs, rb, area_crs,
                 workers, notes, warns, unit):
    """The field survey of this run: (fields ready for the assignment, the meta stored for the next report), or
    (None, None) without a field survey. A season that has the sheet 'Field data' goes on with the layer, id column
    and columns stored in the previous workbook; the sheet is never dropped without a word. boundary_file = the
    boundary when it is one file: a field survey that is that same layer gets no level columns."""
    pf = (prev_meta or {}).get("fields")
    if fields is None and pf:
        stored = Path(pf.get("path") or "")
        if not pf.get("path") or not stored.is_file():
            raise UserError(
                f"the previous workbook has the sheet '{FIELD_SHEET}', made from the field survey layer "
                f"{(pf.get('file') or {}).get('name', '?')}, but that file is not found any more at {pf.get('path')}. "
                f"Give the field survey layer with --fields (its new place), so the sheet goes on.")
        fields = stored.resolve()
        fields_layer = fields_layer or pf.get("layer")
        pc.choose_layer(fields, fields_layer, "field survey", "--fields-layer")
        n = f"the field survey layer of the previous workbook is used for the sheet '{FIELD_SHEET}': {fields.name}."
        print(f"NOTE: {n}")
        notes.append(n)
    if fields is None:
        return None, None
    name = Path(fields).name
    if pf:
        if field_id and [c.casefold() for c in id_list(field_id)] != [c.casefold() for c in id_list(pf["id"])]:
            raise UserError(f"the previous workbook keeps the fields by the id {id_text(pf['id'])}; this run asks "
                            f"for {id_text(field_id)}. The id column must stay the same for the whole season (the "
                            f"history of every field is kept under its id); leave --field-id out or give "
                            f"{','.join(id_list(pf['id']))}.")
        field_id = pf["id"]
        old, sig = pf.get("file") or {}, file_sig(fields)
        if old.get("name") != sig.get("name") or old.get("size") != sig.get("size"):
            warn(warns, f"the field survey layer is not the same file as for the previous report (then "
                        f"{old.get('name', '?')}, {old.get('size', '?')} bytes; now {sig.get('name')}, "
                        f"{sig.get('size')} bytes): it was changed or replaced. The fields are matched by their id "
                        f"({id_text(field_id)}); a field id that is new gets zeros for the earlier reports, and a "
                        f"field id that "
                        f"is gone keeps its row with its earlier numbers. Check that this is the right layer.")
        elif old.get("mtime") != sig.get("mtime"):
            n = (f"the field survey layer {name} has another date than for the previous report (same name and size); "
                 f"it is used as it is now.")
            print(f"NOTE: {n}")
            notes.append(n)
    pc.tick(f"reading the field survey layer ({name})")
    src = read_field_layer(fields, pc.layer_kw(fields).get("layer"))
    src["name"] = name
    id_col = resolve_field_id(src, field_id, name)
    if pf and field_columns is None:
        stored_cols = pf.get("columns") or []
        field_columns = [c for c in stored_cols if c in src["fields"]]
        lost = [c for c in stored_cols if c not in src["fields"]]
        if lost:
            warn(warns, f"the field survey layer has no column {', '.join(lost)} any more; "
                        f"{'it is' if len(lost) == 1 else 'they are'} left out of the sheet '{FIELD_SHEET}'.")
    columns = resolve_field_columns(src, field_columns, id_col, name)
    lcrs = src["crs"] or rcrs
    fb = layer_bounds(fields)
    if not src["crs"]:
        n = f"the field survey layer has no coordinate system; it is taken to be {pc.crs_label(lcrs)} like the report."
        print(f"NOTE: {n}")
        notes.append(n)
    pc.check_degrees("field survey layer", name, lcrs, fb, declared=bool(src["crs"]))
    if rb is not None and fb is not None:
        pc.check_same_place("report", Path(report).name, rcrs, rb, "field survey layer", name, lcrs, fb)
    fl = prepare_fields(src, id_col, columns, area_crs, workers, notes, assume_crs=lcrs)
    field_notes(fl, unit, notes, warns)
    same = boundary_file is not None and Path(fields).resolve() == Path(boundary_file).resolve() and \
        pc.layer_kw(fields).get("layer") == pc.layer_kw(boundary_file).get("layer")
    fl["want_levels"] = not same
    fl["name"] = name
    fmeta = {"path": str(fields), "file": file_sig(fields), "layer": pc.layer_kw(fields).get("layer"),
             "id": id_value(id_col), "columns": columns}
    return fl, fmeta


def survey_levels(path, field_id=None, previous=None, notes=None):
    """The levels when the field survey is also the boundary and no levels were given: its id column(s), so the
    sheet 'Stats' has one row per field too. The id comes from field_id, else from the previous workbook, else
    from find_field_id."""
    if not field_id and previous:
        try:
            field_id = (read_previous(previous)[0].get("fields") or {}).get("id")
        except UserError:
            field_id = None
    src = read_field_layer(path, pc.layer_kw(path).get("layer"))
    cols = resolve_field_id(src, field_id, Path(path).name)
    if POLY_ID in cols:
        raise UserError("with 'each polygon is one field' the field survey cannot give the levels; choose the level "
                        "fields with --levels")
    n = (f"the boundary layer is the field survey: one row per field in every sheet; levels = the field id "
         f"({' > '.join(cols)}).")
    if notes is not None:                       # (printed by run with the other notes of the boundary)
        notes.append(n)
    return [{"field": c, "title": c} for c in cols]


def run(boundary, levels, report, date, out, previous=None, utm=None, unit=None, class_field=None,
        allow_non_utm=False, pivot=True, boundary_layer=None, report_layer=None, workers=None,
        class_names=None, code_map=None, report_kind="auto", confirm_kind=None, empty_units=None,
        confirm_empty=None, level_titles=None, fields=None, fields_layer=None, field_id=None, field_columns=None,
        language=None, decimals=None):
    """boundary = one layer, or several files (one per level), a folder, or one file of stacked layers (a list of
    paths, or a text with several paths); levels = [{'field': name, 'title': title}] from the largest unit
    inwards (with several boundary files it may be empty: found automatically; see plan_boundary);
    date = 'YYYY-MM-DD'; class_names = {code: name} for the codes other than 81 / 82 (a name replaces the code in
    the headers); report_kind = 'auto', 'cumulative' or 'incremental' (see detect_kind); confirm_kind(kind, sure,
    facts) -> kind lets question mode ask the user; level_titles = column titles of levels found automatically.
    fields = the field survey layer for the sheet 'Field data' (optional; a later report of a season that has the
    sheet goes on with the layer stored in the previous workbook); field_id = its id column (default: found, see
    pick_field_id); field_columns = the columns carried into the sheet (default: default_field_columns).
    language = 'en' or 'th' (the texts of the workbook) or 'both' (two workbooks from the same numbers, see
    language_paths) and decimals = decimals shown for areas; None = as in the previous workbook, else English and
    AREA_DECIMALS."""
    if language is not None and language_choice(language) is None:
        raise UserError(f"language must be one of: {', '.join(LANGUAGES)} or {BOTH} (English, Thai or both); "
                        f"got {language!r}")
    language = language_choice(language)
    decimals = check_decimals(decimals) if decimals is not None else None
    if empty_units not in (None, "keep", "drop"):
        raise UserError("empty units must be keep or drop")
    if report_kind not in ("auto",) + KINDS:
        raise UserError("report kind must be auto, cumulative or incremental")
    pc.start_clock()
    t0 = time.time()
    unit = pc.get_unit(unit)
    report, out = Path(report).resolve(), Path(out).resolve()
    b_paths = [p.resolve() for p in as_paths(boundary)]
    if not b_paths:
        raise UserError("give the boundary layer")
    previous = Path(previous).resolve() if previous else None
    workers = max(1, min(workers or pc.n_cpus(), pc.n_cpus()))
    if out.suffix.lower() != ".xlsx":
        raise UserError("the output must end with .xlsx")
    if not out.parent.is_dir():
        raise UserError(f"output folder does not exist: {out.parent}")
    if not pc.folder_writable(out.parent):
        raise UserError(f"cannot write in the output folder {out.parent}")
    prev_read = None
    if previous and language in (None, BOTH):
        # read now: a previous workbook written as one of a pair makes this run 'both' too, and that decides the
        # names of the files written (the two workbooks and the joined boundary)
        prev_read = read_previous_all(previous)
        if language is None and prev_read[0].get("languages"):
            language = BOTH
    for o in ([out] if language != BOTH else language_paths(out)[1].values()):
        lock = excel_lock(o)
        if lock:
            raise UserError(f"the output {o.name} is open in another program ({lock}). Close it in Excel and run "
                            f"again, or choose another output name.")
    single = len(b_paths) == 1 and not b_paths[0].is_dir()
    checks = [(report, "report", report_layer, "--report-layer")]
    if single:
        checks.insert(0, (b_paths[0], "boundary", boundary_layer, "--boundary-layer"))
    elif boundary_layer:
        raise UserError("--boundary-layer works only with one boundary file")
    if fields:
        fields = Path(fields).resolve()
        checks.append((fields, "field survey", fields_layer, "--fields-layer"))
    for p, what, lay, flag in checks:
        if not p.is_file():
            raise UserError(f"{what} file not found: {p}")
        if p.suffix.lower() not in pc.VECTOR_EXTS:
            raise UserError(f"the {what} layer must be a vector file. {pc.FORMAT_HINT}")
        pc.choose_layer(p, lay, what, flag)
    class_field = resolve_class_field(report, class_field)
    levels = [dict(lv) for lv in (levels or [])]
    notes, warns = [], []
    rcrs = layer_crs(report)
    pc.tick("reading the boundary files" if not single else "looking at the boundary layer")
    plan = plan_boundary(b_paths, report, class_field, levels or None,
                         pc.layer_kw(b_paths[0]).get("layer") if single else None, workers, fallback_crs=rcrs)
    if plan is None:
        boundary = b_paths[0]
        if not levels and fields and fields == boundary and \
                pc.layer_kw(fields).get("layer") == pc.layer_kw(boundary).get("layer"):
            levels = survey_levels(fields, field_id, previous, notes)
        if not levels:
            raise UserError(f"choose the level fields of the boundary layer {boundary.name} (--levels); its fields: "
                            + (", ".join(str(n) for n in pc.vector_info(boundary).get("fields", [])) or "none"))
        levels = check_levels([dict(field=lv["field"], title=clean_text(lv.get("title") or lv["field"], 250)
                                    or lv["field"]) for lv in levels], boundary)
        bcrs, bb, b_name = layer_crs(boundary), layer_bounds(boundary), boundary.name
    else:
        if plan["skipped"]:
            notes.append("boundary: left out " + "; ".join(f"{n} ({why})" for n, why in plan["skipped"]) + ".")
        notes.extend(plan["notes"])
        bcrs, bb = plan_crs_bounds(plan)
        b_name = plan["levels"][-1]["name"]
    date = dt.date.fromisoformat(str(date)).isoformat()
    assume = {}
    if not rcrs and not bcrs:
        raise UserError("neither the report nor the boundary layer has a coordinate system (.prj missing)")
    if not bcrs:
        assume["boundary"] = rcrs
        notes.append(f"the boundary layer has no coordinate system; it is taken to be {pc.crs_label(rcrs)} like the report.")
    if not rcrs:
        assume["report"] = bcrs
        notes.append(f"the report has no coordinate system; it is taken to be {pc.crs_label(bcrs)} like the boundary.")
    for n in notes:
        print(f"NOTE: {n}")
    rb = layer_bounds(report)
    bounds = rb or bb
    if bounds is None:
        raise UserError("the report and the boundary layer have no features")
    pc.check_degrees("report", report.name, rcrs or bcrs, rb, declared=bool(rcrs))
    pc.check_degrees("boundary layer", b_name, bcrs or rcrs, bb, declared=bool(bcrs))
    if rb is not None and bb is not None:
        pc.check_same_place("report", report.name, rcrs or bcrs, rb, "boundary layer", b_name, bcrs or rcrs, bb)
    area_crs = pc.resolve_area_crs(utm, rcrs or bcrs, bounds, allow_non_utm)
    sources, cut = None, False
    if plan is not None:
        pc.tick(f"joining {len(plan['levels'])} boundary levels")
        join_levels(plan, area_crs, workers)
        for line in join_lines(plan):
            n = "boundary: " + line[0].lower() + line[1:]
            print(f"NOTE: {n}")
            notes.append(n)
        boundary = write_joined(plan, joined_path(out if language != BOTH else language_paths(out)[0]))
        cut = bool(plan.get("pieces"))
        sources = [{"file": file_sig(x["path"]), "layer": x.get("layer"), "field": x["field"], "level": x["level"]}
                   for x in plan["levels"]]
        if level_titles:
            if len(level_titles) != len(plan["levels"]):
                raise UserError(f"--level-titles has {len(level_titles)} titles, but the boundary has "
                                f"{len(plan['levels'])} levels (" + " > ".join(x["level"] for x in plan["levels"])
                                + "); give one title per level")
            for x, t in zip(plan["levels"], level_titles):
                x["title"] = clean_text(t, 250) or None
        titles = {x["level"]: x.get("title") for x in plan["levels"]}
        levels = check_levels([dict(field=x["level"], title=clean_text(titles[x["level"]] or x["level"], 250)
                                    or x["level"]) for x in plan["levels"]], boundary)
        if assume.get("boundary"):
            assume.pop("boundary")

    prev_meta, prev_values, labels, prev_fvalues = None, {}, {}, None
    if previous:
        if previous in ([out] if language != BOTH else language_paths(out)[1].values()):
            notes.append(f"the new workbook replaces the previous one ({previous.name}); its history is carried "
                         f"over.")
            print(f"NOTE: {notes[-1]}")
        prev_meta, prev_values, read_lab, prev_fvalues = prev_read or read_previous_all(previous)
        if plan is not None and all(lv["title"] == lv["field"] for lv in levels):     # titles of the season
            old = {x["field"]: x.get("title") for x in prev_meta["levels"]}
            levels = [dict(lv, title=old.get(lv["field"]) or lv["title"]) for lv in levels]
        for n in check_previous(prev_meta, levels, unit, area_crs, date, boundary):
            print(f"NOTE: {n}")
            notes.append(n)
        prev_map = prev_meta.get("code_map") or {}
        if code_map and dict(code_map) != dict(prev_map):
            raise UserError(f"the previous workbook reads the classes as: {code_map_text(prev_map) or '82 = harvested'}"
                            f"; this run asks for: {code_map_text(code_map)}. The classes must mean the same for "
                            f"the whole season.")
        code_map = prev_map
        old_lang = language_code(prev_meta.get("language"), "en")
        if language is not None and language != BOTH and language != old_lang:
            n = (f"the previous workbook is in {LANGUAGES[old_lang]}; this workbook is written in "
                 f"{LANGUAGES[language]} (every sheet is written again, so all of it is in {LANGUAGES[language]}; "
                 f"names from your data and column titles you typed stay as they are). The next report keeps "
                 f"{LANGUAGES[language]} unless you choose again.")
            print(f"NOTE: {n}")
            notes.append(n)
        language = language or old_lang
        if decimals is None and prev_meta.get("decimals") is not None:
            decimals = check_decimals(prev_meta["decimals"])
        labels = merge_labels(prev_meta.get("labels"), read_lab)
        for (c, d), text in sorted(read_lab.items()):
            old = {(x["code"], x["date"]): x["text"] for x in prev_meta.get("labels") or []}
            if old.get((c, d)) != text:
                n = f"your column title '{text}' for code {c} on {dmy(d)} is kept."
                print(f"NOTE: {n}")
                notes.append(n)

    language = language or "en"
    decimals = default_decimals(unit) if decimals is None else decimals

    if class_names:
        present = set(other_codes(report, class_field, code_map))
        for c, name in class_names.items():
            c = str(c)
            if c in present:
                labels[(c, date)] = f"{name} on {dmy(date)}"       # carried to later reports (code_label)
            else:
                n = f"the name '{name}' was given for class {c}, but the report holds no such class; it is ignored."
                print(f"NOTE: {n}")
                notes.append(n)

    fl, fmeta = setup_fields(fields, fields_layer, field_id, field_columns, prev_meta, b_paths[0] if single else None,
                             report, rcrs or bcrs, rb, area_crs, workers, notes, warns, unit)
    if fl is not None:
        fl["prev"] = prev_fvalues

    info = {"boundary": str(boundary), "report": str(report), "out": str(out), "date": date,
            "boundary_sources": [str(p) for p in b_paths] if plan is not None else None,
            "previous": str(previous) if previous else None, "utm": crs_text(area_crs), "unit": unit.key,
            "levels": levels, "class_field": class_field, "pivot": bool(pivot),
            "boundary_layer": pc.layer_kw(boundary).get("layer"), "report_layer": pc.layer_kw(report).get("layer"),
            "allow_non_utm": bool(allow_non_utm), "language": language, "decimals": decimals,
            "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            "status": "running", "pid": os.getpid()}
    if language == BOTH:
        info["outs"] = {k: str(v) for k, v in language_paths(out)[1].items()}
    if fmeta:
        info.update(fields=fmeta["path"], fields_layer=fmeta["layer"], field_id=fmeta["id"],
                    field_columns=fmeta["columns"])
    save_last_run(info)
    try:
        res = _run(boundary, levels, report, date, out, previous, area_crs, unit, class_field, pivot, workers,
                   prev_meta, prev_values, labels, notes, warns, assume, t0, code_map, report_kind, confirm_kind,
                   empty_units, confirm_empty, sources, fl, fmeta, cut, language, decimals)
    except KeyboardInterrupt:
        save_last_run(dict(info, status="interrupted"))
        raise
    except BaseException as e:
        save_last_run(dict(info, status="failed", progress=f"{type(e).__name__}: {e}"[:300]))
        raise
    save_last_run(dict(info, status="finished", out=str(res["written"])))
    return res


def _run(boundary, levels, report, date, out, previous, area_crs, unit, class_field, pivot, workers,
         prev_meta, prev_values, labels, notes, warns, assume, t0, code_map=None, report_kind="auto",
         confirm_kind=None, empty_units=None, confirm_empty=None, sources=None, fl=None, fmeta=None, cut=False,
         language="en", decimals=AREA_DECIMALS):
    fields = [lv["field"] for lv in levels]
    code_map = dict(code_map or {})
    if code_map:
        n = f"{code_map_text(code_map)} (as chosen for this season)."
        print(f"NOTE: {n}")
        notes.append(n)
    rep = compute_report(boundary, fields, report, class_field, area_crs, unit, workers, notes, assume, code_map, fl)
    if not rep["n_crop"]:
        raise UserError(f"the report {report.name} holds no polygon with an area: nothing to count.")
    if not rep["values"]:
        raise UserError(
            f"no crop of the report {report.name} lies inside the boundary layer {boundary.name}: the two files "
            f"cover different places. Check that they belong to the same area and that both have their real "
            f"coordinate system.")
    if rep["dup_same"] > 0:
        n = (f"the report holds exact copies of polygons with the same class ({pc.area_text(rep['dup_same'], unit)} "
             f"{unit.text}); each is counted once.")
        print(f"NOTE: {n}")
        notes.append(n)
    if rep["dup_other"] > 0:
        warn(warns, f"the report holds the same polygon twice with DIFFERENT classes "
                    f"({pc.area_text(rep['dup_other'], unit)} {unit.text}); both are counted, so that area is in "
                    f"the table twice. Remove the wrong copy from the report.")
    if rep["shared"] - rep["dup_other"] > max(0.01, 1e-5 * sum(rep["totals"].values())):
        warn(warns, f"polygons of the report overlap each other: at least "
                    f"{pc.area_text(rep['shared'] - rep['dup_other'], unit)} {unit.text} are counted twice (the tool "
                    f"cannot know which polygon is right). Clean the report so that its polygons do not overlap.")
    elif rep["too_much"] > 0:
        warn(warns, f"some boundary units hold more crop than land ({pc.area_text(rep['too_much'], unit)} "
                    f"{unit.text} too much): polygons of the report overlap each other and are counted twice. "
                    f"Dissolve or clean the report.")
    cs = rep["codes"]
    if HARVEST not in cs:
        others = [c for c in cs if c not in (REMAIN, HARVEST)]
        if others:
            warn(warns, f"the report holds no class 82 (harvested); its classes are {', '.join(cs)}. Every class "
                        f"other than 82 is counted as remaining, so harvested = 0. If another class means "
                        f"harvested, run again and name it (question mode asks; flags: --harvested-code).")
    if rep["overlap"] > 0:
        n = (f"boundary polygons overlap each other ({pc.area_text(rep['overlap'], unit)} {unit.text} in all); "
             f"crop there is counted once, for the polygon that comes first in the boundary file.")
        print(f"NOTE: {n}")
        notes.append(n)
    file_total = sum(rep["totals"].values())
    eps = 0.5 * 10 ** -unit.decimals

    # ---- checks against the previous workbook
    kind = "cumulative"
    values = {k: dict(v) for k, v in prev_values.items()}
    reports = list(prev_meta["reports"]) if prev_meta else []
    if prev_meta:
        pd_ = max(r["date"] for r in reports)
        prev_tot = {k: sum(v.get(pd_, {}).values()) for k, v in prev_values.items()}
        prev_h = sum(v.get(pd_, {}).get(HARVEST, 0.0) for v in prev_values.values())
        prev_T = sum(prev_tot.values())
        prev_R = prev_T - prev_h
        prev_harv = {k: v.get(pd_, {}).get(HARVEST, 0.0) for k, v in prev_values.items()}
        now_rows = {k: sum(v.values()) for k, v in rep["values"].items()}
        if sum(rep["outside"].values()):
            now_rows[OUTSIDE_KEY] = sum(rep["outside"].values())
        kind, sure, kfacts = detect_kind(now_rows, prev_tot, prev_harv, eps)
        facts = {"report": file_total, "previous_total": prev_T, "previous_harvested": prev_h,
                 "previous_remaining": prev_R, "previous_date": pd_, "unit": unit, **kfacts}
        if report_kind in KINDS:
            kind = report_kind
        elif confirm_kind is not None:
            kind = confirm_kind(kind, sure, facts)
        elif not sure:
            a_ = lambda v: pc.area_text(v, unit)          # noqa: E731
            raise UserError(
                f"cannot tell whether this report is cumulative or incremental. Its area is {a_(file_total)} "
                f"{unit.text}; the whole crop on {dmy(pd_)} was {a_(prev_T)} and the cane still remaining was "
                f"{a_(prev_R)}. Of the {a_(prev_h)} {unit.text} harvested before, the rows holding "
                f"{a_(kfacts['fits_cumulative'])} look cumulative (the whole crop of the row is in the report again), "
                f"the rows holding {a_(kfacts['fits_incremental'])} look incremental (only the remaining cane of the "
                f"row is in the report) and the rows holding {a_(kfacts['fits_neither'])} fit neither. Check that "
                f"the report and the boundary are the right ones, then say which kind it is with --report-kind "
                f"cumulative or --report-kind incremental.")
        if kind == "incremental":
            n = (f"this report is INCREMENTAL: it covers only the cane that was remaining on {dmy(pd_)} "
                 f"({pc.area_text(prev_R, unit)} {unit.text}). Its class 82 is the harvest since then; the "
                 f"{pc.area_text(prev_h, unit)} {unit.text} harvested before are carried over.")
            print(f"NOTE: {n}")
            notes.append(n)
            # what each row should hold now = what was remaining there before
            prev_tot = {k: prev_tot[k] - prev_values[k].get(pd_, {}).get(HARVEST, 0.0) for k in prev_tot}
        now_tot = {k: sum(v.values()) for k, v in rep["values"].items()}
        if sum(rep["outside"].values()):
            now_tot[OUTSIDE_KEY] = sum(rep["outside"].values())
        changed = []
        for k in set(prev_tot) | set(now_tot):
            a, b = prev_tot.get(k, 0.0), now_tot.get(k, 0.0)
            if abs(b - a) > TOTAL_TOL_ABS and abs(b - a) > TOTAL_TOL_REL * max(abs(a), abs(b)):
                changed.append((k, a, b))
        gone = [k for k in prev_tot if prev_tot[k] >= eps and now_tot.get(k, 0.0) < eps]      # (incremental: rows
        # that were fully harvested before have nothing remaining, so they are not in this list)
        new = [k for k in now_tot if now_tot[k] >= eps and prev_tot.get(k, 0.0) < eps]
        if gone:
            warn(warns, f"{pc.plural(len(gone), 'row')} of the previous workbook {'has' if len(gone) == 1 else 'have'} "
                        f"no crop in this report (kept with zeros): " + names_text(gone, levels))
        if new:
            warn(warns, f"{pc.plural(len(new), 'row')} {'is' if len(new) == 1 else 'are'} new in this report "
                        f"(zeros for the earlier reports): " + names_text(new, levels))
        changed = [c for c in changed if c[0] not in gone and c[0] not in new]
        if changed:
            changed.sort(key=lambda c: -abs(c[2] - c[1]))
            items = [f"{key_name(k, levels)} {pc.area_text(a, unit)} -> {pc.area_text(b, unit)} "
                     f"({'+' if b >= a else ''}{pc.area_text(b - a, unit)})" for k, a, b in changed[:10]]
            more = f" and {len(changed) - 10} more" if len(changed) > 10 else ""
            warn(warns, f"the total crop area changed since {dmy(pd_)} (more than 0.01 %) in "
                        f"{pc.plural(len(changed), 'row')}: " + "; ".join(items) + more
                 + (". An incremental report should cover exactly what was remaining in each row; check the report."
                    if kind == "incremental" else
                    ". Cumulative reports should keep each row's total; check the report."))

    # ---- add this report
    now = {k: dict(v) for k, v in rep["values"].items()}
    if rep["outside"]:
        now[OUTSIDE_KEY] = dict(rep["outside"])
    carried = 0.0
    if prev_meta and kind == "incremental":
        # stored like a cumulative report: harvested so far = harvested before + harvested in this report, so every
        # later step (periods, totals, dashboard) works the same for both kinds
        for k, v in prev_values.items():
            before = v.get(pd_, {}).get(HARVEST, 0.0)
            if before:
                row = now.setdefault(k, {})
                row[HARVEST] = row.get(HARVEST, 0.0) + before
                carried += before
    for k, v in now.items():
        values.setdefault(k, {})[date] = v
    if prev_meta:
        whole = file_total + carried
        if abs(whole - prev_T) > max(KIND_TOL * prev_T, eps):
            warn(warns, f"the whole crop area changed from {pc.area_text(prev_T, unit)} on {dmy(pd_)} to "
                        f"{pc.area_text(whole, unit)} {unit.text} "
                        f"({'+' if whole >= prev_T else ''}{pc.area_text(whole - prev_T, unit)}), with this report "
                        f"read as {kind.upper()}. If crop was really added or removed this is right; if not, the "
                        f"report may be of the other kind (--report-kind) and the harvested areas would be wrong.")
    codes = list(rep["codes"])
    if carried and HARVEST not in codes:
        codes = sorted(codes + [HARVEST], key=natural_key)
    reports.append({"date": date, "codes": codes, "file": file_sig(report), "class_field": class_field,
                    "total": file_total, "kind": kind if prev_meta else "first"})
    reports.sort(key=lambda r: r["date"])
    tab = Table3(values, reports, levels, labels, unit, rep["all_keys"])
    # units of the boundary layer without any crop: rows with zeros (default) or left out. The choice of the first
    # report is kept in the workbook, so every report of a season has the same rows.
    if empty_units is None:
        empty_units = (prev_meta or {}).get("empty_units")
    if empty_units is None:
        # a previous workbook of an older version of this tool left such units out: stay with that
        empty_units = "drop" if prev_meta else "keep"
        if tab.no_crop and confirm_empty is not None:
            n_units = len(tab.keys) - (1 if tab.outside else 0)
            empty_units = "keep" if confirm_empty(len(tab.no_crop), n_units) else "drop"
    if empty_units == "drop":
        tab = Table3(values, reports, levels, labels, unit, rep["all_keys"], keep_empty=False)
    tab.levels_titles = [lv["title"] for lv in levels]
    tab.shown_dec = decimals                 # numbers as the workbook shows and computes them (Table3.numbers)
    fs = None
    if fl is not None:
        fs = field_history(fl, fmeta, rep, prev_meta, reports, date, kind, labels, levels, unit, warns, notes)
        fs["tab"].shown_dec = decimals
    outside_now = sum(values.get(OUTSIDE_KEY, {}).get(date, {}).values())    # with what was carried over
    if tab.outside:
        n = (f"{pc.area_text(outside_now, unit)} {unit.text} of crop lie outside every boundary polygon in this "
             f"report; they are in the row '{OUTSIDE}'.")
        print(f"NOTE: {n}")
        notes.append(n)

    # ---- negative periods
    neg = []
    for k in tab.keys:
        nums = tab.numbers(k)
        for i, d in enumerate(tab.dates):
            if round(nums["period"][i], decimals) < 0:
                neg.append((k, d, nums["period"][i]))
    if neg:
        items = [f"{key_name(k, levels)} on {dmy(d)}: {pc.area_text(v, unit)}" for k, d, v in neg[:10]]
        warn(warns, f"the harvested area went DOWN (negative harvest in the period) in {pc.plural(len(neg), 'case')}: "
                    + "; ".join(items) + (f" and {len(neg) - 10} more" if len(neg) > 10 else "")
                    + ". The values are written as they are and highlighted.")

    # ---- write
    pc.tick("writing the workbook" if language != BOTH else "writing the two workbooks (English and Thai)")
    meta = {"tool": TOOL, "format_version": FORMAT_VERSION, "unit": unit.key, "crs": crs_text(area_crs),
            "levels": levels, "boundary": file_sig(boundary), "reports": reports,
            "labels": [{"code": c, "date": d, "text": t} for (c, d), t in sorted(labels.items())],
            "code_map": code_map, "empty_units": empty_units, "written": time.strftime("%Y-%m-%d %H:%M:%S"),
            "language": language, "decimals": decimals}
    if sources:
        meta["boundary_sources"] = sources              # the files the joined boundary was made from
    if cut or (prev_meta or {}).get("cut_levels"):
        meta["cut_levels"] = True                       # the rows are pieces of crossing levels (kept all season)
    if fs is not None:
        meta["fields"] = dict(fmeta, first_date=fs["first_date"])
    job = (tab, levels, unit, area_crs, meta, {"report": report.name, "boundary": boundary.name},
           previous.name if previous else None, pivot, fs)
    if language != BOTH:
        written, note, facts = write_one(job, language, out)
        if note:
            warn(warns, note)
        files = {language: written}
    else:
        files = {}
        for lang, (written, note, facts_l) in zip(("en", "th"), write_pair(job, language_paths(out)[1])):
            files[lang] = written
            if note:
                warn(warns, note)
            if lang == "en":
                facts = facts_l
        written = files["en"]
    pc.tick("done")

    # ---- result
    tot = tab.totals()
    table_total = tot["total"]
    expected = file_total + carried                    # an incremental report + what was harvested before
    diff = table_total - expected
    ok = abs(diff) <= max(CHECK_TOL_REL * abs(expected), 10 ** -unit.decimals)
    res = {"written": str(written), "out": str(out), "totals": tot, "file_total": file_total, "table_total": table_total,
           "check_ok": ok, "kind": kind, "carried": carried, "prev_total": prev_T if prev_meta else None, "rows": len(tab.keys), "left_out": len(tab.left_out), "no_crop": len(tab.no_crop), "left_out_area": tab.left_out_area,
           "outside": outside_now, "warnings": warns, "notes": notes, "dates": tab.dates, "facts": facts,
           "values": values, "codes": rep["codes"], "unit": unit.key,
           "joined": str(boundary) if sources else None,
           "files": {k: str(v) for k, v in files.items()}}
    if fs is not None:
        ff = facts["fields"]
        f_expected = file_total + fs["carried"]
        f_diff = ff["sheet_total"] - f_expected
        tol_f = lambda x: max(CHECK_TOL_REL * abs(x), 10 ** -unit.decimals)          # noqa: E731
        # an independent check: the fields and the boundary units are two different overlays and two different
        # histories; on every report date of the sheet they must give the same totals per class
        cross = []
        for d in fs["tab"].dates:
            a, b = {}, {}
            for v in fs["values"].values():
                for c, x in v.get(d, {}).items():
                    a[c] = a.get(c, 0.0) + x
            for v in values.values():
                for c, x in v.get(d, {}).items():
                    b[c] = b.get(c, 0.0) + x
            bad = [c for c in set(a) | set(b) if abs(a.get(c, 0.0) - b.get(c, 0.0)) > tol_f(b.get(c, 0.0))]
            if bad:
                cross.append((d, bad))
        neg_out = [c for c, x in rep["foutside"].items() if x < -10 ** -unit.decimals]
        survey_total = sum(fs["survey"].values())
        ok_f = abs(f_diff) <= tol_f(f_expected) and not cross and not neg_out and not fs["too_much"]
        if cross:
            warn(warns, f"the sheet '{FIELD_SHEET}' and the sheet 'Stats' do not give the same totals on "
                        + ", ".join(f"{dmy(d)} (class {', '.join(c)})" for d, c in cross) + ". Please report this.")
        if neg_out:
            warn(warns, f"the crop outside every field came out below zero (class {', '.join(neg_out)}): polygons of "
                        f"the field survey overlap and the crop there is counted twice. Clean the field survey.")
        res["fields"] = dict(ff, expected=f_expected, carried=fs["carried"], name=fs["name"], id_col=fs["id_col"],
                             columns=fs["columns"], first_date=fs["first_date"], too_much=fs["too_much"],
                             cross_ok=not cross, survey_total=survey_total, check_ok=ok_f)
    print_result(tab, res, unit, area_crs, written, previous, levels, time.time() - t0, rep)
    return res


# ---------------------------------------------------------------- writing one workbook or the pair
PARALLEL_PAIR = True        # --language both: the two workbooks are written in two processes where fork exists
_PAIR_JOB = None            # (job, outs) of the pair being written; read by the forked processes


def build_one(job, lang, both=False):
    """The workbook of one language from the numbers of the run: (workbook, facts). job = the arguments of
    build_workbook; its meta is copied, so the job can serve the second language unchanged. both = the workbook
    is one of a pair (the hidden sheet keeps 'languages', so a later report goes on in both)."""
    tab, levels, unit, area_crs, meta, info, prev_name, pivot, fs = job
    meta = copy.deepcopy(meta)
    meta["language"] = lang
    if both:
        meta["languages"] = ["en", "th"]
    return build_workbook(tab, levels, unit, area_crs, meta, info, prev_name, pivot, fs)


def write_one(job, lang, out):
    """Build the workbook of one language and save it in place. Returns (path written, note or None, facts)."""
    wb, facts = build_one(job, lang)
    written, note = save_atomic(wb, out)
    return written, note, facts


def _temp_one(job, lang, tmp):
    """Build the workbook of one language of the pair and save it to its temporary file; returns its facts."""
    wb, facts = build_one(job, lang, both=True)
    save_temp(wb, tmp)
    return facts


def _write_forked(lang):
    """One workbook of the pair, in a forked process (its messages are not printed: the parent prints once)."""
    job, temps = _PAIR_JOB
    with open(os.devnull, "w") as quiet, contextlib.redirect_stdout(quiet):
        return _temp_one(job, lang, temps[lang])


def _temps_forked(job, temps):
    """The two temporary files written at the same time in two forked processes: {lang: facts}, or None when
    the processes cannot be used (no fork, a process could not start or was killed); then nothing of them is
    left. An error inside a process (a full disk, no permission ...) is raised as it is, once."""
    global _PAIR_JOB
    import multiprocessing as mp
    if not (PARALLEL_PAIR and sys.platform.startswith("linux") and "fork" in mp.get_all_start_methods()):
        return None
    from concurrent.futures import ProcessPoolExecutor
    from concurrent.futures.process import BrokenProcessPool
    _PAIR_JOB = (job, temps)
    try:
        with ProcessPoolExecutor(2, mp_context=mp.get_context("fork")) as ex:
            try:
                futs = {lang: ex.submit(_write_forked, lang) for lang in ("en", "th")}
            except (OSError, BrokenProcessPool):            # fork itself failed (no memory, too many processes)
                return None
            try:
                return {lang: f.result() for lang, f in futs.items()}
            except BrokenProcessPool:                       # a process was killed (out of memory ...)
                for t in temps.values():
                    remove_temp(t)
                return None
    finally:
        _PAIR_JOB = None


def write_pair(job, outs):
    """The English and the Thai workbook of one run: [(path, note, facts) for en, th]. Both are built from the same
    tables; only the texts differ. On Linux the two are written at the same time in two forked processes (each
    gets the tables without copying them); on other systems one after the other. Both are saved to hidden
    temporary files first and moved into place only when BOTH are complete: after any failure the files of the
    earlier run are left as they were and no temporary file is left."""
    temps = {lang: temp_path(outs[lang]) for lang in ("en", "th")}
    try:
        facts = _temps_forked(job, temps)
        if facts is None:
            facts = {lang: _temp_one(job, lang, temps[lang]) for lang in ("en", "th")}
        return [swap_in(temps[lang], outs[lang]) + (facts[lang],) for lang in ("en", "th")]
    finally:
        for t in temps.values():
            remove_temp(t)


def id_match_key(key):
    """The form of a field id used to find its history: 101, 101.0 and '101' are one id, and so are 'FA' and 'fa'
    (a layer saved again in another format, or in another order, keeps the history of its fields). A two-column
    id matches on both values."""
    if key == OUTSIDE_KEY:
        return key
    if len(key) > 1:                                  # a two-column id: both values
        return tuple(None if v is None else code_text(v).casefold() for v in key)
    v = key[0]
    return None if v is None else code_text(v).casefold()


def field_history(fl, fmeta, rep, prev_meta, reports, date, kind, labels, levels, unit, warns, notes):
    """The per-field history with this report added (the same rules as for the units of the table: an incremental
    report adds the harvest of the earlier reports of every field) and everything the sheet 'Field data' needs."""
    fprev = fl.get("prev")
    if fprev:
        # the history is kept under the id as it is written now (id_match_key)
        now_ids = {id_match_key(k): k for k in fl["ids"]}
        moved = {}
        for k in list(fprev):
            new_k = now_ids.get(id_match_key(k))
            if new_k is not None and new_k != k:
                moved[new_k] = fprev.pop(k)
        for k, v in moved.items():
            fprev.setdefault(k, {}).update(v)
    pd_ = max(r["date"] for r in reports if r["date"] != date) if prev_meta else None
    now = {k: dict(v) for k, v in rep["fvalues"].items()}
    if rep["foutside"]:
        now[OUTSIDE_KEY] = dict(rep["foutside"])
    crop_now = {k: sum(v.values()) for k, v in now.items()}
    carried = 0.0
    if fprev is not None and kind == "incremental":
        for k, v in fprev.items():
            before = v.get(pd_, {}).get(HARVEST, 0.0)
            if before:
                row = now.setdefault(k, {})
                row[HARVEST] = row.get(HARVEST, 0.0) + before
                carried += before
    values = {k: dict(v) for k, v in (fprev or {}).items()}
    for k, v in now.items():
        values.setdefault(k, {})[date] = v
    first_date = (prev_meta.get("fields") or {}).get("first_date") if fprev is not None else date
    late = None
    if prev_meta and fprev is None:
        n_before = len([r for r in reports if r["date"] < date])
        late = {"date": date, "n": n_before}           # a note line of the sheet (write_field_sheet)
        extra = ""
        if kind == "incremental":
            raise UserError(
                f"the previous workbook has no field data and this report is incremental (it covers only the cane "
                f"that was remaining on {dmy(pd_)}). The harvest of the earlier reports cannot be given to the "
                f"fields, so every field's crop, status and dates would be wrong. Make the workbooks again from the "
                f"first report of the season with the field survey (--fields), or run this report without it.")
        warn(warns, f"the previous workbook has no field data: the sheet '{FIELD_SHEET}' starts with this report "
                    f"({dmy(date)}). The per-field values of the earlier reports are not known, so the harvest start "
                    f"and completion dates are found from this report on." + extra)
    ids = fl["ids"]
    idset = set(ids)
    gone = [k for k in values if k != OUTSIDE_KEY and k not in idset]
    if gone:
        warn(warns, f"{pc.plural(len(gone), 'field id')} of the previous workbook {'is' if len(gone) == 1 else 'are'} "
                    f"not in the field survey layer any more; {'its row is' if len(gone) == 1 else 'their rows are'} "
                    f"kept (the earlier report columns as they were, nothing in this report) with the status "
                    f"'{ST_GONE}' and no dates: " + ", ".join(id_shown(k) for k in sorted(
                        gone, key=row_sort_key)[:10]) + (f" and {len(gone) - 10} more" if len(gone) > 10 else ""))
    freports = [r for r in reports if r["date"] >= first_date]
    ftab = Table3(values, freports, [{"field": c, "title": c} for c in fl["id_cols"]], labels, unit, ids,
                  keep_empty=True)
    f = 1.0 / unit.m2
    survey = {k: float(a) * f for k, a in zip(ids, fl["survey"])}
    tol = max(10 ** -unit.decimals, 0.0)
    too_much = [k for k in ids if crop_now.get(k, 0.0) - survey[k] > max(tol, 1e-4 * survey[k])]
    if too_much:
        warn(warns, f"{pc.plural(len(too_much), 'field')} of the field survey "
                    f"{'holds' if len(too_much) == 1 else 'hold'} more crop in this report than "
                    "their own area (e.g. " + ", ".join(id_shown(k) for k in too_much[:5]) + "): polygons of the "
                    "report overlap each other there and are counted twice. Clean the report.")
    units = {}
    if fl.get("want_levels"):
        units = {k: u for k, u in zip(ids, fl["units"])}
    return {"tab": ftab, "values": values, "id_col": fl["id_col"], "id_cols": fl["id_cols"],
            "columns": fl["columns"], "gone": set(gone),
            "attrs": dict(zip(ids, fl["attrs"])), "survey": survey, "units": units,
            "level_titles": [lv["title"] for lv in levels] if fl.get("want_levels") else None,
            "name": fl["name"], "late_start": late, "first_date": first_date, "carried": carried,
            "too_much": len(too_much)}


def key_name(k, levels):
    if k == OUTSIDE_KEY:
        return OUTSIDE
    return " / ".join(str(shown(v)) for v in k)


def names_text(keys, levels, limit=10):
    keys = sorted(keys, key=lambda k: (k == OUTSIDE_KEY, row_sort_key(k) if k != OUTSIDE_KEY else ()))
    t = ", ".join(key_name(k, levels) for k in keys[:limit])
    return t + (f" and {len(keys) - limit} more" if len(keys) > limit else "")


def print_result(tab, res, unit, area_crs, written, previous, levels, seconds, rep):
    tot = res["totals"]
    T, H, R = tot["total"], tot["harvested"], tot["remaining"]
    a = lambda v: pc.area_text(v, unit)          # noqa: E731
    p = lambda v: pc.pct_text(v, T).rjust(9)     # noqa: E731
    last = dmy(tab.dates[-1])
    period = (f"  Harvested in this period ({dmy(tab.dates[-2])} to {last})" if len(tab.dates) > 1
              else f"  Harvested in this period (first report, {last})")
    table = [(f"Report of {last}", unit.header, "% of crop"),
             ("  Total crop area", a(T), p(T)),
             ("  Harvested so far (82)", a(H), p(H)),
             ("  Remaining (all codes but 82)", a(R), p(R)),
             (period, a(tot["period"][-1]), p(tot["period"][-1]))]
    for c in tab.other[tab.dates[-1]]:
        v = tot["other"][(c, tab.dates[-1])]
        table.append((f"    of which code {c} (counted as remaining)", a(v), p(v)))
    expected = res["file_total"] + res.get("carried", 0.0)
    diff = res["table_total"] - expected
    pct = 100 * diff / expected if expected else 0.0
    check = [("  Report total (all polygons)", a(res["file_total"]))]
    if res.get("kind") == "incremental":
        check += [("  + harvested before this report (carried over)", a(res.get("carried", 0.0))),
                  ("  = whole crop", a(expected))]
    check += [("  Table total (all rows)", a(res["table_total"])),
             ("  Difference", a(diff), f"({abs(pct):.4f} %)  {'OK' if res['check_ok'] else 'CHECK'}")]
    if res.get("prev_total") is not None:
        ch = expected - res["prev_total"]
        big = abs(ch) > max(KIND_TOL * res["prev_total"], 10 ** -unit.decimals)
        check.append(("  Whole crop in the report before", a(res["prev_total"]),
                      f"(change {'+' if ch >= 0 else ''}{a(ch)})  {'CHECK' if big else 'OK'}"))
    if len(tab.dates) > 1:
        check.extend(pc.wrap_rows(
            "Report kind: incremental (covers only the cane remaining in the report before)." if res.get("kind") == "incremental"
            else "Report kind: cumulative (covers the whole crop again)."))
    if res["outside"] > 0:
        check.extend(pc.wrap_rows(f"Crop outside the boundary: {a(res['outside'])} {unit.text}"
                                  + (f" (row '{OUTSIDE}')." if tab.outside else " (too small for a row).")))
    if not res["check_ok"]:
        check.extend(pc.wrap_rows(f"WARNING: the table total differs from the report total by {pct:.4f} % "
                                  f"(more than 0.01 %)."))
    rows = [("  Rows written (combinations of the levels)", f"{len(tab.keys) - (1 if tab.outside else 0):,}"),
            (("  Left out: units without crop", f"{len(tab.left_out):,}") if tab.left_out else
             ("  of which without crop in any report (zeros)", f"{len(tab.no_crop):,}"))]
    if tab.left_out_area > 0:
        small = 10 ** -unit.decimals
        amount = a(tab.left_out_area) if round(tab.left_out_area, unit.decimals) > 0 else f"less than {small:g}"
        rows.extend(pc.wrap_rows(f"Crop not in a row (left-out units and crop outside the boundary too small "
                                 f"for a row): {amount} {unit.text}."))
    rows.append(("  Boundary features / distinct combinations", f"{rep['n_features']:,} / {rep['n_keys']:,}"))
    rows.append(("  Crop polygons in the report", f"{rep['n_crop']:,}"))
    w = res["warnings"]
    warn_rows = [(f"  {len(w)} warning{'s' if len(w) != 1 else ''} above" if w else "  none",)]
    lv_text = " > ".join(lv["field"] + (f" ('{lv['title']}')" if lv["title"] != lv["field"] else "") for lv in levels)
    settings = [(f"  Levels      : {lv_text}",),
                (f"  Projection  : {pc.crs_label(area_crs)}",),
                (f"  Unit        : {unit.text}",),
                (f"  Reports     : {len(tab.dates)} ({', '.join(dmy(d) for d in tab.dates)})",)]
    if len(res.get("files") or {}) > 1:
        files = [(f"  Workbook : {res['files'][k]} ({LANGUAGES[k]})",) for k in ("en", "th")]
    else:
        files = [(f"  Workbook : {written}",)]
    if res.get("joined"):
        files.extend(pc.wrap_rows(f"Boundary : {res['joined']} (the boundary files joined into one layer; "
                                  f"use it for the next reports or open it in QGIS)"))
    if previous:
        files.append((f"  Previous : {previous}",))
    if not res["facts"].get("pivot"):
        files.append(("  Pivot    : left out (--no-pivot); the plain cross-table is on the Pivot sheet",))
    sections = [("", table), ("Area check (the table must hold the whole report)", check)]
    fd = res.get("fields")
    if fd:
        fexp = fd["expected"]
        fdiff = fd["sheet_total"] - fexp
        fpct = 100 * fdiff / fexp if fexp else 0.0
        fcheck = [("  Crop in the fields (all field rows)", a(fd["crop_in_fields"])),
                  (f"  + crop outside every field (row '{F_OUTSIDE}')", a(fd["outside"])),
                  ("  = Field data total", a(fd["sheet_total"])),
                  ("  Report total (all polygons)", a(res["file_total"]))]
        if fd["carried"]:
            fcheck += [("  + harvested before this report (carried over)", a(fd["carried"])),
                       ("  = whole crop", a(fexp))]
        fcheck.append(("  Difference", a(fdiff), f"({abs(fpct):.4f} %)"))
        fcheck.append(("  Same totals as 'Stats' on every report date", "", "OK" if fd["cross_ok"] else "CHECK"))
        fcheck.append(("  Fields holding more crop than their own area", f"{fd['too_much']:,}",
                       "OK" if not fd["too_much"] else "CHECK"))
        fcheck.append(("  Field data check", "", "OK" if fd["check_ok"] else "CHECK"))
        if not fd["check_ok"]:
            fcheck.extend(pc.wrap_rows("WARNING: the Field data check failed (see the warnings above)."))
        st = fd["status"]
        fcheck += [("  Fields (field ids of the survey)", f"{fd['fields']:,}"),
                   ("  of which without crop", f"{fd['no_crop']:,}")]
        fcheck += [(f"  {s}", f"{st[s]:,}") for s in STATUSES]
        if fd["first_date"] != tab.dates[0]:
            fcheck.extend(pc.wrap_rows(f"The field values start with the report of {dmy(fd['first_date'])}."))
        sections.append((f"Field data check (the sheet '{FIELD_SHEET}' must hold the whole report)", fcheck))
        settings.append((f"  Fields      : {fd['name']} (id column {fd['id_col']}, "
                         f"{pc.plural(len(fd['columns']), 'column')} carried)",))
    sections += [("Rows", rows), ("Warnings", warn_rows), ("Settings used", settings), ("Files", files),
                 ("", [(f"Time     : {seconds:.1f} s",)])]
    pc.print_result_block("RESULT", sections)


# ---------------------------------------------------------------- question mode
def _xlsx_out_check(raw):
    p = Path(pc.clean_path(raw))
    stem = None
    if p.suffix.lower() in (".xlsx", ".xls", ".xlsm", ".csv"):
        stem, p = p.stem, p.parent
    r, hint = pc._folder_check(str(p))
    if hint:
        return None, hint
    return (r[0], stem), None


def _xlsx_name_check(a):
    a = a.strip()
    if Path(a).suffix.lower() in (".xlsx", ".xls", ".xlsm", ".csv"):
        a = a[:-len(Path(a).suffix)].rstrip()
    return pc.output_name_check(a)


def is_twin(path, previous):
    """True when path is the other language file of the pair the previous workbook belongs to (x_en / x_th)."""
    prev = Path(previous).resolve()
    if not LANG_TAIL.search(prev.stem):
        return False
    return Path(path).resolve() in set(p.resolve() for p in language_paths(prev)[1].values()) - {prev}


def ask_out(default_dir, default_stem, previous=None, label="7) Output folder"):
    folder, stem = pc.ask_text(label, str(default_dir), _xlsx_out_check)
    stem_def = stem or default_stem
    while True:
        stem = pc.ask_text("   Output name (saved as .xlsx)", stem_def, _xlsx_name_check)
        out = folder / (stem + ".xlsx")
        stem_def = stem
        lock = excel_lock(out)
        if lock:
            print(f"   {out.name} is open in another program ({lock}). Close it in Excel or choose another name.")
            continue
        if out.exists():
            if previous and out.resolve() == Path(previous).resolve():
                if not pc.ask_yes_no(f"   {out.name} is the workbook of the previous report. Replace it with the "
                                     f"new one (its history is carried over)?", False):
                    continue
            elif previous and is_twin(out, previous) and made_by_this_tool(out):
                if not pc.ask_yes_no(f"   {out.name} is the other file of the previous report "
                                     f"({Path(previous).name}). Replace it with the new one?", False):
                    continue
            elif made_by_this_tool(out):
                if not pc.ask_yes_no(f"   {out.name} was made by an earlier run of this tool. Replace it?", True):
                    continue
            elif not pc.ask_yes_no(f"   {out.name} already exists. Overwrite?", False):
                continue
        return out


MAX_LEVELS = 6                 # question mode: more levels than this is a mistake (asked again)


def ask_levels(fields, defaults):
    """'How many levels ...' then the field of every level (number or name, never twice) and its title.
    Nothing is asked that has only one possible answer: a layer with one field has one level, and the last
    level takes the only field left. Levels chosen from many values to few are offered in the right order."""
    names = [f[0] for f in fields]
    n_values = {f[0]: f[1] for f in fields}
    old = defaults.get("levels") or []
    old_ok = old if all(lv.get("field") in names for lv in old) else []
    n_def = str(len(old_ok) or 1)

    top = min(MAX_LEVELS, len(names))
    n_def = str(min(int(n_def), top))

    def n_check(a):
        if a.strip().isdigit() and 1 <= int(a) <= top:
            return int(a), None
        if a.strip().isdigit() and int(a) > MAX_LEVELS:
            return None, (f"{int(a)} levels is too many: a level is one column whose values make the rows (e.g. "
                          f"province, then district), not every column of the layer. Type a number from 1 to {top}; "
                          f"most workbooks have 1 to 4.")
        return None, f"Type a number from 1 to {top}."
    if len(names) == 1:
        n = 1
        print("2) The layer has one field, so the statistics have one level.")
    else:
        print("   A level is a column whose values make the rows, e.g. province, district. Most workbooks have 1 to 4.")
        n = pc.ask_text("2) How many levels do you want statistics for?", n_def, n_check)
    levels = []
    for i in range(n):
        used = [lv["field"] for lv in levels]

        def f_check(a, used=used):
            a = a.strip()
            if a.isdigit() and 1 <= int(a) <= len(names):
                name = names[int(a) - 1]
            elif a in names:
                name = a
            else:
                low = [x for x in names if x.casefold() == a.casefold()]
                if len(low) != 1:
                    return None, f"Type a number from the list (1 to {len(names)}) or a field name."
                name = low[0]
            if name in used:
                return None, f"{name} is already level {used.index(name) + 1}. Choose another field."
            return name, None
        dflt = None
        if i < len(old_ok) and old_ok[i]["field"] not in used:
            dflt = str(names.index(old_ok[i]["field"]) + 1)
        q = (f"   Field for level {i + 1} (the largest areas)" if i == 0
             else f"   Field for level {i + 1} (inside level {i})")
        free = [x for x in names if x not in used]
        if len(free) == 1:                                # one field left: nothing to choose
            name = free[0]
            print(f"{q}: {name}  (the only field{' left' if used else ''})")
        else:
            name = pc.ask_text(q, dflt, f_check)
        t_def = name
        if i < len(old_ok) and old_ok[i]["field"] == name and old_ok[i].get("title"):
            t_def = old_ok[i]["title"]

        def t_check(a):
            t = clean_text(a, 250)
            return (t, None) if t else (None, "Type a title, or press Enter to keep the field name.")
        title = pc.ask_text("   Column title for this level", t_def, t_check)
        levels.append({"field": name, "title": title})
    counts = [n_values.get(lv["field"], 0) for lv in levels]
    if any(a > b for a, b in zip(counts, counts[1:])):    # e.g. 26 small units chosen above 8 large ones
        was = " > ".join(f"{lv['title']} ({pc.plural(c, 'value')})" for lv, c in zip(levels, counts))
        better = [lv for _, _, lv in sorted(zip(counts, range(len(levels)), levels))]
        now = " > ".join(lv["title"] for lv in better)
        print(f"   Your order is {was}. The largest areas come first and usually have the fewest values.")
        if pc.ask_yes_no(f"   Use the order {now} instead?", True):
            levels = better
    return levels


def _prev_check(levels, boundary_fields):
    def check(a):
        if a.strip() in ("0", "-"):
            return "", None
        p = Path(pc.clean_path(a))
        try:
            meta, _, _ = read_previous(p)
        except UserError as e:
            return None, str(e)[0].upper() + str(e)[1:]
        return (p, meta), None
    return check


def paths_text(paths):
    """Paths as one answer: one path, or several separated by '; '."""
    if isinstance(paths, (str, Path)):
        return str(paths)
    return "; ".join(str(p) for p in paths) if paths else None


def _boundary_check(a):
    """The answer to the boundary question: one file, several files or a folder -> list of Paths."""
    paths = [Path(p) for p in split_paths(a)]
    if not paths:
        return None, "Please type an answer."
    for p in paths:
        if not p.exists():
            return None, f"File or folder not found: {p}. Paste the full path (several files: separate them with ;)."
        if p.is_file() and p.suffix.lower() not in pc.VECTOR_EXTS:
            return None, f"{p.name}: the boundary must be a vector file. {pc.FORMAT_HINT}"
    if len(paths) == 1 and paths[0].is_file():
        try:
            pc.list_layers(paths[0])
        except UserError as e:
            return None, str(e)[0].upper() + str(e)[1:]
    return paths, None


def ask_source_field(src):
    """Question mode: the one question asked when the name field of a boundary file is not clear."""
    fields = source_fields(src)
    names = [f[0] for f in fields]
    print(f"   {src['name']} has {len(names)} fields and the tool cannot tell which one holds the unit names:")
    for line in field_list_lines(fields):
        print(line)

    def check(a):
        a = a.strip()
        if a.isdigit() and 1 <= int(a) <= len(names):
            return names[int(a) - 1], None
        low = [x for x in names if x.casefold() == a.casefold()]
        return (low[0], None) if len(low) == 1 else (None, f"Type a number from 1 to {len(names)} or a field name.")
    return pc.ask_text(f"   Field with the unit names in {src['path'].name}", None, check)


def edit_plan(plan):
    """Question mode, 'e' at the summary: change the order of the files (or leave one out), the field of a file
    and the column titles. Returns the levels for plan_boundary."""
    lv = plan["levels"]
    print("   Files, largest unit first:")
    for i, x in enumerate(lv, 1):
        print(f"   {i}) {x['name']} - field {x['field']} ({pc.plural(x['n'], 'polygon')})")

    def o_check(a):
        nums = [t for t in re.split(r"[\s,;>]+", a.strip()) if t]
        if not all(t.isdigit() and 1 <= int(t) <= len(lv) for t in nums):
            return None, (f"Type numbers from 1 to {len(lv)}, largest unit first, e.g. "
                          f"{','.join(map(str, range(len(lv), 0, -1)))}.")
        nums = [int(t) for t in nums]
        if len(set(nums)) != len(nums):
            return None, "Each number only once."
        if len(nums) < 2:
            return None, "Keep at least two files (one file on its own: give it as the only boundary file)."
        return nums, None
    order = pc.ask_text("   Order, largest unit first (leave a number out to leave that file out)",
                        ",".join(str(i) for i in range(1, len(lv) + 1)), o_check)
    out = []
    for k in order:
        x = lv[k - 1]
        fields = source_fields(x)
        names = [f[0] for f in fields]
        field = x["field"]
        if len(names) > 1:
            print(f"   Fields of {x['name']}:")
            for line in field_list_lines(fields):
                print(line)

            def f_check(a, names=names):
                a = a.strip()
                if a.isdigit() and 1 <= int(a) <= len(names):
                    return names[int(a) - 1], None
                low = [n for n in names if n.casefold() == a.casefold()]
                if len(low) == 1:
                    return low[0], None
                return None, f"Type a number from 1 to {len(names)} or a field name."
            field = pc.ask_text(f"   Field with the unit names in {x['path'].name}", str(names.index(field) + 1),
                                f_check)

        def t_check(a):
            t = clean_text(a, 250)
            return (t, None) if t else (None, "Type a title, or press Enter to keep the one in [ ].")
        title = pc.ask_text("   Column title for this level", x.get("title") or (x["level"] if field == x["field"]
                                                                               else field), t_check)
        out.append({"file": str(x["path"]), "layer": x.get("layer"), "field": field, "title": title})
    return out


def confirm_plan(plan, paths, report=None, class_field=None, layer=None, workers=1):
    """Question mode: one summary of the levels found and one question. Enter = go on; e = change."""
    while True:
        join_levels(plan, plan["work_crs"], workers)
        print()
        for line in plan_summary(plan):
            print(f"   {line}")
        while True:
            ans = pc._input("   Is this right? [Y = yes, e = change]: ").strip().lower()
            if ans in ("", "y", "yes", "e", "edit", "n", "no", "c", "change"):
                break
            print("   Type y (or press Enter) if it is right, e to change it.")
        if ans in ("", "y", "yes"):
            return plan
        specs = edit_plan(plan)
        plan = plan_boundary(paths, report, class_field, specs, layer, workers)


def ask_boundary(defaults, workers):
    """Question 1. One ordinary layer: (path, None, layer). Several files, a folder or one file of stacked layers:
    (paths, plan, layer) after the summary was confirmed. A file that cannot be used is said and asked again."""
    while True:
        paths = pc.ask_text("1) Boundary layer (.shp / .gpkg / .geojson; several files, one per level, or a folder "
                            "also work)", paths_text(defaults.get("boundary")), _boundary_check)
        single = len(paths) == 1 and paths[0].is_file()
        layer = pc.ask_layer(paths[0], "boundary layer") if single else None
        old = defaults.get("levels") or []
        given = old if old and all(lv.get("file") for lv in old) and \
            paths_text(paths) == paths_text(defaults.get("boundary")) else None
        try:
            plan = plan_boundary(paths, None, None, given, layer if single and pc.layer_kw(paths[0]) else None,
                                 workers, ask_field=ask_source_field)
            if plan is None:
                return paths[0], None, layer
            return paths, confirm_plan(plan, paths, None, None, layer if single and pc.layer_kw(paths[0]) else None,
                                       workers), layer
        except UserError as e:
            print(f"   {str(e)[0].upper() + str(e)[1:]}")


SURVEY_MIN_POLYGONS = 200          # a layer looks like a field survey with at least this many polygons ...
SURVEY_MAX_MEDIAN_M2 = 0.5e6       # ... whose median area is below 0.5 km2 (districts and provinces are far larger)


def looks_like_survey(src):
    """True when a layer looks like a field survey: many polygons (SURVEY_MIN_POLYGONS or more) and small ones
    (median area under SURVEY_MAX_MEDIAN_M2, measured in the UTM zone of the data)."""
    if src["n"] < SURVEY_MIN_POLYGONS:
        return False
    gm = _metric_geoms(src)
    if gm is None:
        return False
    gm = gm[~shapely.is_missing(gm)]
    return bool(len(gm)) and float(np.median(shapely.area(gm))) < SURVEY_MAX_MEDIAN_M2


def offer_survey(path, layer):
    """Question mode, after question 1 with one layer: when it looks like a field survey and its field id is
    found (find_field_id), one line and one question instead of the level questions. Yes = the levels are the id
    column(s) and the same layer makes the sheet 'Field data' (only the carried columns are asked). Returns
    {'levels', 'fset'} or None (the level questions follow)."""
    try:
        n_feat = int(pc.vector_info(path).get("features") or 0)
        if 0 <= n_feat < SURVEY_MIN_POLYGONS:                 # a small layer is not read (-1 = count not known)
            return None
        src = read_field_layer(path, pc.layer_kw(path).get("layer"))
        if not looks_like_survey(src):
            return None
        cols, _ = find_field_id(src)
    except UserError:
        return None
    if cols is None:
        print(f"   This layer looks like a field survey ({src['n']:,} polygons), but no column tells its fields "
              f"apart. Choose the levels below, or give it as the field survey at question 5b.")
        return None
    n_ids = id_check(src, cols)["ids"]
    print(f"   This layer looks like a field survey ({n_ids:,} fields, id: {id_text(cols)}).")
    if not pc.ask_yes_no("   Make the field-wise workbook, one row per field?", True):
        return None
    id_cols, columns = ask_field_choice(path, pc.layer_kw(path).get("layer"), id_value(cols), quiet_id=True)
    return {"levels": [{"field": c, "title": c} for c in id_list(id_cols)],
            "fset": {"fields": Path(path), "fields_layer": layer, "field_id": id_cols, "field_columns": columns}}


def ask_language(label, default=None):
    """'N) Language of the workbook' (English, Thai or both); returns 'en', 'th' or 'both'."""
    default = language_choice(default, "en")
    print(f"{label} Language of the workbook: 1) English   2) Thai   3) Both (two workbooks, English and Thai)")

    def check(a):
        c = language_choice(a)
        return (c, None) if c else (None, "Type 1 (English), 2 (Thai) or 3 (both).")
    return pc.ask_text("   Choose a number or type the name", {"en": "1", "th": "2", BOTH: "3"}[default], check)


def check_pair(out, language, previous, label):
    """With 'both' the two files <name>_en.xlsx and <name>_th.xlsx are written instead of the name asked for: the
    same checks as ask_out for each of them (open in Excel, already there). Returns the output name to use (asked
    again when a file cannot be written or should not be replaced)."""
    prev = Path(previous).resolve() if previous else None
    confirmed = {Path(out).resolve()} if Path(out).exists() else set()      # ask_out has asked about it already
    while language == BOTH:
        ok = True
        for o in language_paths(out)[1].values():
            lock = excel_lock(o)
            if lock:
                print(f"   {o.name} is open in another program ({lock}). Close it in Excel or choose another name.")
                ok = False
            elif o.exists() and o.resolve() not in confirmed:
                if prev and o.resolve() == prev:
                    ok = pc.ask_yes_no(f"   {o.name} is the workbook of the previous report. Replace it with the "
                                       f"new one (its history is carried over)?", False)
                elif prev and is_twin(o, prev) and made_by_this_tool(o):
                    ok = pc.ask_yes_no(f"   {o.name} is the other file of the previous report ({prev.name}). Replace "
                                       f"it with the new one?", False)
                elif made_by_this_tool(o):
                    ok = pc.ask_yes_no(f"   {o.name} was made by an earlier run of this tool. Replace it?", True)
                else:
                    ok = pc.ask_yes_no(f"   {o.name} already exists. Overwrite?", False)
            if not ok:
                break
        if ok:
            break
        out = ask_out(out.parent, out.stem, previous, label=label)
        confirmed = {Path(out).resolve()} if Path(out).exists() else set()
    return out


def out_text(out, language):
    """The output as the answers list shows it: one file, or the two files of 'both'."""
    if language != BOTH:
        return str(out)
    en, th = language_paths(out)[1].values()
    return f"{en}\n                and {th.name}"


def interactive(defaults):
    print("Harvest statistics workbook - answer the questions, Enter keeps the [default].\n")
    exts = pc.VECTOR_EXTS
    workers = pc.n_cpus()
    boundary, plan, b_layer = ask_boundary(defaults, workers)
    survey = None
    if plan is None:
        fields = layer_fields(boundary)
        if not fields:
            raise UserError(f"the boundary layer {boundary.name} has no attribute fields to group by")
        survey = offer_survey(boundary, b_layer)
        if survey is not None:
            levels = survey["levels"]
        else:
            print(f"   Fields of {boundary.name}:")
            for line in field_list_lines(fields):
                print(line)
            levels = ask_levels(fields, defaults)
    else:
        b_paths = boundary
        b_layer = b_layer if len(b_paths) == 1 and pc.layer_kw(b_paths[0]) else None
        levels = plan_levels(plan)
        fields = []

    report = pc.ask_text("3) Harvest report layer of this date (.shp / .gpkg / .geojson)", defaults.get("report"),
                         pc._file_check(exts, "report layer"))
    r_layer = pc.ask_layer(report, "report layer")
    if plan is not None and any(x["path"].resolve() == Path(report).resolve() for x in plan["levels"]):
        print("   The report is one of the boundary files; it is left out of the boundary.")
        keep = [x for x in plan_levels(plan) if Path(x["file"]).resolve() != Path(report).resolve()]
        plan = confirm_plan(plan_boundary(b_paths, report, None, keep if len(keep) >= 2 else None, b_layer, workers,
                                          ask_field=ask_source_field), b_paths, report, None, b_layer, workers)
        levels = plan_levels(plan)
    rnames = [str(n) for n in pc.vector_info(report).get("fields", [])]
    pred = [n for n in rnames if n.casefold() == "predicted"]
    if len(pred) == 1:
        class_field = pred[0]
        print(f"   Class field: {class_field}")
    else:
        if not rnames:
            raise UserError(f"the report {report.name} has no attribute fields (a class field is needed)")
        print("   The report has no field 'predicted'. Its fields:")
        for i, n in enumerate(rnames, 1):
            print(f"   {i}) {n}")

        def c_check(a):
            a = a.strip()
            if a.isdigit() and 1 <= int(a) <= len(rnames):
                return rnames[int(a) - 1], None
            return (a, None) if a in rnames else (None, f"Type a number from 1 to {len(rnames)} or a field name.")
        cd = defaults.get("class_field")
        class_field = pc.ask_text("   Class field", str(rnames.index(cd) + 1) if cd in rnames else None, c_check)

    found = dates_in_name(report)
    if len(found) > 1:
        print(f"   The file name holds {len(found)} dates: {', '.join(d.isoformat() for d in found)}.")
    ddef = found[-1].isoformat() if found else None
    edit = bool(defaults.get("edit"))                     # a second round after 'e' at Start?: the answers given
    if edit and defaults.get("date"):
        ddef = defaults["date"]
    date = pc.ask_text("4) Report date (YYYY-MM-DD or DD-MM-YYYY)", ddef, parse_date).isoformat()

    last_out = defaults.get("out")
    prev_def = last_out if last_out and Path(last_out).is_file() and made_by_this_tool(last_out) else None
    if edit:
        prev_def = defaults.get("previous")
    q = ("5) Workbook of the previous report (type 0 if this is the first report)" if prev_def
         else "5) Workbook of the previous report (Enter = this is the first report)")
    previous, prev_meta = None, None
    while True:
        if prev_def:
            ans = pc.ask_text(q, prev_def, _prev_check(levels, fields))
        else:
            raw = pc._input(f"{q}: ").strip()
            ans = "" if raw == "" else None
            if ans is None:
                v, hint = _prev_check(levels, fields)(raw)
                if hint:
                    print(f"   {hint}")
                    continue
                ans = v
        if ans == "":
            break
        previous, prev_meta = ans
        pf = [x["field"] for x in prev_meta["levels"]]
        if plan is not None and pf != [x["level"] for x in plan["levels"]]:
            print(f"   That workbook has the levels {', '.join(pf)}; the boundary files give "
                  f"{', '.join(x['level'] for x in plan['levels'])}. The levels must stay the same for the whole "
                  f"season.")
            previous, prev_meta = None, None
            continue
        if plan is None and pf != [lv["field"] for lv in levels]:
            print(f"   That workbook has the levels {', '.join(pf)}; you chose "
                  f"{', '.join(lv['field'] for lv in levels)}. The levels must stay the same for the whole season.")
            names = [f[0] for f in fields]
            if all(f in names for f in pf) and pc.ask_yes_no("   Use its levels?", True):
                levels = [dict(x) for x in prev_meta["levels"]]
            else:
                previous, prev_meta = None, None
                continue
        dates = [r["date"] for r in prev_meta["reports"]]
        if date in dates or date < max(dates):
            why = ("already contains the report of " + dmy(date)) if date in dates else (
                f"ends on {dmy(max(dates))}, after this report ({dmy(date)})")
            print(f"   That workbook {why}. Give the workbook of the report just before {dmy(date)}.")
            previous, prev_meta = None, None
            continue
        old_t = [x.get("title") or x["field"] for x in prev_meta["levels"]]
        if [lv["title"] for lv in levels] != old_t:
            print(f"   The previous workbook uses the column titles: {', '.join(old_t)}.")
            if pc.ask_yes_no("   Use the same titles?", True):
                for lv, t in zip(levels, old_t):
                    lv["title"] = t
        break

    if survey is not None and not (prev_meta or {}).get("fields"):
        fset = survey["fset"]                    # the boundary is the field survey: no question 5b
    else:
        fset = ask_fields(defaults, prev_meta, edit)

    code_map = ask_code_map(report, class_field, (prev_meta or {}).get("code_map"),
                            defaults.get("code_map") if edit else None)
    class_names = ask_class_names(report, class_field, previous, defaults.get("class_names") if edit else None,
                                  code_map)

    b_crs, b_bounds = plan_crs_bounds(plan) if plan is not None else (layer_crs(boundary), layer_bounds(boundary))
    rcrs = layer_crs(report) or b_crs
    if not rcrs:
        raise SystemExit("Stopped: neither the report nor the boundary layer has a coordinate system (.prj missing).")
    bounds = layer_bounds(report) or b_bounds
    if bounds is None:
        raise UserError("the report and the boundary layer have no features")
    crs = pyproj.CRS(rcrs)
    opts = pc.utm_options(crs, bounds)
    north = pc.data_centre(crs, bounds)[1] >= 0
    fixed_crs = pyproj.CRS(prev_meta["crs"]) if prev_meta else None
    fixed_unit = pc.get_unit(prev_meta["unit"]) if prev_meta else None
    if opts:
        print("6) Projection used to calculate areas (detected from the data extent):")
        for i, (c, label, note) in enumerate(opts, 1):
            print(f"   {i}) {label}  EPSG:{c.to_epsg()}  ({note})")
    else:
        print("6) The data cross the 180 degree meridian: no UTM zone can be suggested.")
    if fixed_crs is not None:
        dflt = crs_text(fixed_crs)
        print(f"   The previous workbook used {pc.crs_label(fixed_crs)}; Enter keeps it (it must stay the same).")
    else:
        dflt = pc.default_area_crs(defaults.get("utm"), crs, bounds, opts)
        pc.say_earlier_choice(dflt)
    allow = False
    while True:
        utm = pc.ask_text("   Choose number, zone (e.g. 47N) or EPSG code" if opts else
                          "   Type a zone (e.g. 1S) or EPSG code", dflt, lambda a: pc.parse_crs_msg(a, north, opts))
        if fixed_crs is not None and utm != fixed_crs:
            print(f"   The previous workbook used {pc.crs_label(fixed_crs)}. The projection must stay the same for "
                  f"the whole season, because the history is not recomputed.")
            continue
        is_utm, far = pc.area_crs_notes(utm, crs, bounds)
        if not is_utm:
            print(f"   {pc.NON_UTM_NOTE}")
            if not pc.ask_yes_no(f"   Use {utm.name} anyway?", False):
                continue
            allow = True
        if far:
            print(f"   {far}")
            if not pc.ask_yes_no("   Use it anyway?", False):
                continue
        break
    while True:
        unit = pc.ask_unit("  ", fixed_unit or defaults.get("unit"))
        if fixed_unit is not None and unit.key != fixed_unit.key:
            print(f"   The previous workbook is in {fixed_unit.text}. The unit must stay the same for the whole "
                  f"season, because the history is not recomputed.")
            continue
        break
    if edit and defaults.get("out_edit"):
        out = ask_out(Path(defaults["out_edit"]).parent, Path(defaults["out_edit"]).stem, previous)
    else:
        out = ask_out(report.parent, report.stem + "_stats", previous)
    language = ask_language("8)", defaults.get("language") if edit else
                            default_choice(defaults.get("language"), prev_meta))
    out = check_pair(out, language, previous, "7) Output folder")
    print("\nYour answers:")
    bl = f" (layer {b_layer})" if b_layer and pc.layer_kw(b_paths[0] if plan is not None else boundary) else ""
    rl = f" (layer {r_layer})" if pc.layer_kw(report) else ""
    print(f"  boundary    : {paths_text(boundary)}{bl}")
    for i, lv in enumerate(levels, 1):
        if plan is not None:
            t = f" (column title '{lv['title']}')" if lv["title"] != plan["levels"][i - 1]["level"] else ""
            print(f"  level {i}     : {plan['levels'][i - 1]['level']} from {Path(lv['file']).name}{t}")
            continue
        t = f" (column title '{lv['title']}')" if lv["title"] != lv["field"] else ""
        print(f"  level {i}     : {lv['field']}{t}")
    print(f"  report      : {report}{rl}\n  class field : {class_field}\n  report date : {dmy(date)}")
    if code_map:
        print(f"  classes     : {code_map_text(code_map)}")
    for c, name in class_names.items():
        print(f"  class {c:<6}: " + (f"named '{name}'" if name != c else "keeps its code as the name"))
    print(f"  previous    : {previous if previous else 'none (first report)'}")
    if fset["fields"]:
        print(f"  fields      : {fset['fields']} (id column{'s' if len(id_list(fset['field_id'])) > 1 else ''} "
              f"{id_text(fset['field_id'])}"
              + (f"; {pc.plural(len(fset['field_columns']), 'column')} carried)" if fset["field_columns"] is not None
                 else "; columns as in the previous workbook)"))
    print(f"  projection  : {utm.name} (EPSG:{utm.to_epsg()})")
    print(f"  unit        : {unit.text}")
    print(f"  output      : {out_text(out, language)}")
    print(f"  language    : {CHOICE_TEXT[language]}")
    choice = pc.ask_start()
    if choice == "cancel":
        print("Cancelled.")
        return None
    if choice == "edit":
        raise pc.EditAnswers(dict(edit=True, boundary=paths_text(boundary), report=str(report), levels=levels,
                                  utm=crs_text(utm), unit=unit.key, class_field=class_field, date=date,
                                  previous=str(previous) if previous else None, class_names=class_names,
                                  out_edit=str(out), code_map=code_map, language=language,
                                  fields=str(fset["fields"]) if fset["fields"] else "",
                                  fields_layer=fset["fields_layer"],
                                  field_id=fset["field_id"], field_columns=fset["field_columns"]))
    return dict(boundary=boundary, levels=levels, report=report, date=date, out=out, previous=previous, utm=utm,
                unit=unit, class_field=class_field, allow_non_utm=allow, boundary_layer=b_layer, report_layer=r_layer,
                class_names=class_names, code_map=code_map, language=language, **fset)


def _fields_check(a):
    """The answer to the field survey question: a vector file, or 0 / - for none."""
    if a.strip() in ("0", "-"):
        return "", None
    return pc._file_check(pc.VECTOR_EXTS, "field survey layer")(a)


def ask_id_column(src, cand, path):
    """Question mode: the ONE question asked when the field id is not clear: a column, two columns (an id that
    starts again in each group) or 0 = each polygon is one field. Returns the id as a list of columns."""
    names = src["fields"]
    if cand:
        print(f"   The tool cannot tell which column holds the field id ({', '.join(cand)} could all be it). Columns:")
    else:
        print("   The tool cannot tell which column holds the field id: no column and no pair of columns tells the "
              "fields apart. Columns:")
    for line in field_list_lines(source_fields(src)):
        print(line)
    print("   Type one column, or two columns (e.g. 3,7) when the id starts again in each mill or group, or 0 when "
          "each polygon is one field (numbered in file order).")

    def one(a):
        if a.isdigit() and 1 <= int(a) <= len(names):
            return names[int(a) - 1]
        low = [x for x in names if x.casefold() == a.casefold()]
        return low[0] if len(low) == 1 else None

    def check(a):
        a = a.strip()
        if a == "0":
            return [POLY_ID], None
        parts = [t.strip() for t in a.split(",") if t.strip()]
        got = [one(t) for t in parts]
        if not parts or len(parts) > 2 or None in got or len(set(got)) != len(got):
            return None, f"Type a number from 1 to {len(names)} or a column name, two of them comma separated, or 0."
        return got, None
    return pc.ask_text("   Column with the field id", None, check)


def ask_field_choice(path, layer, given_id=None, given_cols=None, quiet_id=False):
    """Question mode, after the field survey layer: the id column(s) (asked only when not clear) and the columns
    carried into the sheet (one line, one question). Returns (id as a list of columns, columns)."""
    src = read_field_layer(path, layer)
    names = src["fields"]
    if not names:
        raise UserError(f"the field survey layer {Path(path).name} has no attribute columns (a field id is needed)")
    given = [c for c in id_list(given_id) if c in names or c == POLY_ID]
    if given and len(given) == len(id_list(given_id)):
        id_cols = given
    else:
        id_cols, cand = find_field_id(src)
        if id_cols is None:
            id_cols = ask_id_column(src, cand, path)
    if not quiet_id:
        print(f"   Field id column{'s' if len(id_cols) > 1 else ''}: {id_text(id_cols)}"
              + (" (together; the id starts again in each " + id_cols[0] + ")" if len(id_cols) > 1 else ""))
    if given_cols is not None and all(c in names for c in given_cols):
        cols = [c for c in given_cols if c not in id_cols]
        out = {}
    else:
        cols, out = default_field_columns(src, id_cols)
    print(f"   Columns carried into the sheet ({len(cols)}): {', '.join(cols) if cols else 'none'}")
    if out:
        print("   Left out: " + "; ".join(f"{', '.join(v)} ({k})" for k, v in out.items()))

    def drop(a):
        words = [w.strip() for w in a.split(",") if w.strip()]
        if not words:
            return cols, None
        gone = []
        for w in words:
            hit = [c for c in cols if c == w] or [c for c in cols if c.casefold() == w.casefold()]
            if len(hit) != 1:
                return None, f"{w} is not in the list. Type names from the list, comma separated, or press Enter."
            gone.append(hit[0])
        return [c for c in cols if c not in gone], None
    raw = pc._input("   Enter = keep these, or type the names to leave out (comma separated): ")
    while True:
        val, hint = drop(raw)
        if hint is None:
            return id_value(id_cols), val
        print(f"   {hint}")
        raw = pc._input("   Enter = keep these, or type the names to leave out (comma separated): ")


def ask_fields(defaults, prev_meta, edit=False):
    """Question mode: the field survey layer for the sheet 'Field data'. One question (Enter = none), then the id
    column only when it is not clear and the columns in one line. A season that has the sheet goes on with its layer
    without a question; when that file is gone, its new place is asked."""
    none = {"fields": None, "fields_layer": None, "field_id": None, "field_columns": None}
    pf = (prev_meta or {}).get("fields")
    if pf:
        stored = Path(pf.get("path") or "")
        if pf.get("path") and stored.is_file():
            print(f"   Field survey layer (from the previous workbook): {stored}")
            return {"fields": stored, "fields_layer": pf.get("layer"), "field_id": pf["id"],
                    "field_columns": None}
        print(f"   The previous workbook has the sheet '{FIELD_SHEET}', made from the field survey layer "
              f"{(pf.get('file') or {}).get('name', '?')}, but that file is not found any more at {pf.get('path')}.")
        path = pc.ask_text("   Field survey layer (its new place)", None, pc._file_check(pc.VECTOR_EXTS,
                                                                                         "field survey layer"))
        layer = pc.ask_layer(path, "field survey layer")
        return {"fields": path, "fields_layer": layer, "field_id": pf["id"], "field_columns": None}
    dflt = defaults.get("fields") or None
    if dflt and not Path(dflt).is_file():
        dflt = None
    q = "5b) Field survey layer for a field-wise sheet"
    while True:
        if dflt:
            ans = pc.ask_text(q + " (type 0 for none)", dflt, _fields_check)
        else:
            raw = pc._input(f"{q} (Enter = none): ").strip()
            if raw == "":
                return none
            ans, hint = _fields_check(raw)
            if hint:
                print(f"   {hint}")
                continue
        if ans == "":
            return none
        try:
            layer = pc.ask_layer(ans, "field survey layer")
            same = edit and dflt and Path(dflt).resolve() == Path(ans).resolve()
            id_col, cols = ask_field_choice(ans, pc.layer_kw(ans).get("layer"),
                                            defaults.get("field_id") if same else None,
                                            defaults.get("field_columns") if same else None)
        except UserError as e:
            print(f"   {str(e)[0].upper() + str(e)[1:]}")
            continue
        return {"fields": Path(ans), "fields_layer": layer, "field_id": id_col, "field_columns": cols}


def ask_class_names(report, class_field, previous, given=None, code_map=None):
    """Ask a name for every class code other than 81 / 82 (Enter keeps the name typed just before, else the
    name used in the previous workbook, else the code)."""
    names = {}
    others = other_codes(report, class_field, code_map)
    if not others:
        return names
    known = {}
    if previous:
        try:
            pm, _, renamed = read_previous(previous)
            known = merge_labels(pm.get("labels"), renamed)
        except Exception:
            known = {}
    print(f"   The report holds {pc.plural(len(others), 'class', 'classes')} other than 81 and 82: "
          f"{', '.join(others)}.")
    print("   Such a class gets its own column and is counted as remaining crop. Give it a name, or press "
          "Enter to keep what is in [ ].")
    for c in others:
        names[c] = pc.ask_text(f"   Name for class {c}", (given or {}).get(c) or code_label(c, known) or c,
                               class_name_check)
    return names


def ask_kind(kind, sure, facts):
    """Question mode: say what the area of the new report shows and let the user confirm the kind."""
    u = facts["unit"]

    def a(v):
        return pc.area_text(v, u)
    print(f"\n   This report covers {a(facts['report'])} {u.text}. On {dmy(facts['previous_date'])} the whole crop was "
          f"{a(facts['previous_total'])} and the cane still remaining was {a(facts['previous_remaining'])}.")
    if kind == "incremental":
        print("   So it covers only the cane that was REMAINING before: its class 82 is the harvest since then,")
        print("   and it is added to what was harvested before.")
        q = "   Is that right (the report was made on the previous remaining cane)?"
    else:
        print("   So it covers the WHOLE crop again: its class 82 is everything harvested so far.")
        q = "   Is that right (the report was made on the whole crop area)?"
    if sure:
        if pc.ask_yes_no(q, True):
            return kind
        return "cumulative" if kind == "incremental" else "incremental"
    print("   NOTE: the areas do NOT match clearly, so the tool cannot be sure. Of the area harvested before:")
    print(f"     {a(facts.get('fits_cumulative', 0.0))} {u.text} is in rows that look cumulative (whole crop of the row again),")
    print(f"     {a(facts.get('fits_incremental', 0.0))} {u.text} is in rows that look incremental (only the remaining cane),")
    print(f"     {a(facts.get('fits_neither', 0.0))} {u.text} is in rows that fit neither.")
    print("   Check that the report and the boundary are the right ones, then say how the report was made.")
    while True:
        ans = pc._input("   Type c = cumulative (whole crop area) or i = incremental (previous remaining cane): ")
        ans = ans.strip().lower()
        if ans in ("c", "cumulative"):
            return "cumulative"
        if ans in ("i", "incremental"):
            return "incremental"
        print("   Please type c or i.")


def ask_empty(n_empty, n_units):
    """Question mode, first report: keep the units without crop as rows with zeros?"""
    print(f"\n   {n_empty:,} of the {n_units:,} units of the boundary layer have no crop in this report.")
    print("   Yes = they are written as rows with zeros, so the table has as many rows as the boundary layer")
    print("         (for example every field of a field survey).")
    print("   No  = they are left out; the table shows only the units with crop.")
    return pc.ask_yes_no("   Keep the units without crop as rows with zeros?", True)


def next_report(last):
    """The short way for the second and later reports of a season: this folder's last run finished and its
    workbook is still there, so only the new report is asked; boundary, levels, titles, projection and unit
    come from that workbook. Returns the answers for run(), or None to go through all the questions."""
    try:
        prev = Path(last["out"])
        boundary = Path(last["boundary"])
        if last.get("status") != "finished" or not prev.is_file() or not boundary.is_file() \
                or not made_by_this_tool(prev):
            return None
        meta, _, _ = read_previous(prev)
        levels = [dict(x) for x in meta["levels"]]
        dates = sorted(r["date"] for r in meta["reports"])
        unit = pc.get_unit(meta["unit"])
        crs = pyproj.CRS(meta["crs"])
        names = [f[0] for f in layer_fields(boundary)]
        if any(lv["field"] not in names for lv in levels):
            return None
    except Exception:
        return None
    lv_text = " > ".join(lv.get("title") or lv["field"] for lv in levels)
    print("This folder already holds a season:")
    print(f"  workbook    : {prev}")
    print(f"  reports     : {len(dates)} ({', '.join(dmy(d) for d in dates[-6:])})")
    print(f"  boundary    : {boundary}")
    print(f"  levels      : {lv_text}")
    print(f"  projection  : {pc.crs_label(crs)}")
    print(f"  unit        : {unit.text}")
    print("  language    : " + (CHOICE_TEXT[BOTH] if meta.get("languages") else
                                   LANGUAGES[language_code(meta.get("language"), "en")]))
    pf = meta.get("fields")
    if pf:
        print(f"  fields      : {pf.get('path')} (id column{'s' if len(id_list(pf.get('id'))) > 1 else ''} "
              f"{id_text(pf.get('id'))})")
    if not pc.ask_yes_no("Add the next report to this season? (n = answer all the questions again)", True):
        print()
        return None
    fset = {}
    if pf:
        stored = Path(pf.get("path") or "")
        if pf.get("path") and stored.is_file():
            fset = {"fields": stored, "fields_layer": pf.get("layer")}
        else:
            print(f"   The sheet '{FIELD_SHEET}' of this season was made from the field survey layer "
                  f"{(pf.get('file') or {}).get('name', '?')}, but that file is not found any more at "
                  f"{pf.get('path')}.")
            path = pc.ask_text("   Field survey layer (its new place)", None,
                               pc._file_check(pc.VECTOR_EXTS, "field survey layer"))
            fset = {"fields": path, "fields_layer": pc.ask_layer(path, "field survey layer")}
    given = {}
    while True:
        while True:
            report = pc.ask_text("1) Harvest report layer of the new date (.shp / .gpkg / .geojson)",
                                 given.get("report"), pc._file_check(pc.VECTOR_EXTS, "report layer"))
            sig = file_sig(report)
            if any(isinstance(r.get("file"), dict) and r["file"].get("name") == sig.get("name")
                   and r["file"].get("size") == sig.get("size") and r["file"].get("mtime") == sig.get("mtime")
                   for r in meta["reports"]):
                print("   That report is already in the workbook. Give the report of the new date.")
                given.pop("report", None)
                continue
            break
        r_layer = pc.ask_layer(report, "report layer")
        rnames = [str(n) for n in pc.vector_info(report).get("fields", [])]
        wanted = ([n for n in rnames if n == last.get("class_field")]
                  or [n for n in rnames if n.casefold() == "predicted"])
        if not wanted:
            print(f"   The report has no class field '{last.get('class_field') or 'predicted'}': all the questions "
                  "are asked.\n")
            return None
        class_field = wanted[0]
        found = dates_in_name(report)
        ddef = given.get("date") or (found[-1].isoformat() if found else None)

        def d_check(a):
            d, hint = parse_date(a)
            if hint:
                return None, hint
            if d.isoformat() <= dates[-1]:
                return None, f"The workbook already ends on {dmy(dates[-1])}; the new report must be later."
            return d, None
        if ddef and ddef <= dates[-1]:
            ddef = None
        date = pc.ask_text("2) Report date (YYYY-MM-DD or DD-MM-YYYY)", ddef, d_check).isoformat()
        class_names = ask_class_names(report, class_field, prev, given.get("class_names"), meta.get("code_map"))
        if given.get("out"):
            out = ask_out(Path(given["out"]).parent, Path(given["out"]).stem, prev, label="3) Output folder")
        else:
            out = ask_out(report.parent, report.stem + "_stats", prev, label="3) Output folder")
        language = ask_language("4)", given.get("language") or default_choice(last.get("language"), meta))
        out = check_pair(out, language, prev, "3) Output folder")
        print("\nYour answers:")
        print(f"  report      : {report}\n  class field : {class_field}\n  report date : {dmy(date)}")
        for c, name in class_names.items():
            print(f"  class {c:<6}: " + (f"named '{name}'" if name != c else "keeps its code as the name"))
        print(f"  previous    : {prev}")
        print(f"  output      : {out_text(out, language)}")
        print(f"  language    : {CHOICE_TEXT[language]}")
        print(f"  from the previous workbook: boundary {boundary.name}, levels {lv_text}, {unit.text}, "
              f"{pc.crs_label(crs)}" + (f", field survey {Path(fset['fields']).name}" if fset else ""))
        choice = pc.ask_start()
        if choice == "cancel":
            print("Cancelled.")
            return {}
        if choice == "start":
            break
        given = dict(report=str(report), date=date, class_names=class_names, out=str(out), language=language)
        print(pc.EDIT_NOTE)
    return dict(boundary=boundary, levels=levels, report=report, date=date, out=out, previous=prev, utm=crs,
                unit=unit, class_field=class_field, allow_non_utm=True, boundary_layer=last.get("boundary_layer"),
                report_layer=r_layer, class_names=class_names, language=language, **fset)


def describe_last(last):
    state = last.get("status", "?")
    if state == "running" and pc._pid_alive(last.get("pid")) is False:
        state = "interrupted"
    print("A previous run was found:")
    print(f"  (remembered for this folder: {pc.last_run_home(__file__)})")
    print(f"  boundary    : {last['boundary']}")
    for i, lv in enumerate(last.get("levels") or [], 1):
        t = f" (column title '{lv.get('title')}')" if lv.get("title") and lv.get("title") != lv.get("field") else ""
        print(f"  level {i}     : {lv.get('field')}{t}")
    print(f"  report      : {last['report']}  ({dmy(last['date']) if last.get('date') else '?'})")
    print(f"  previous    : {last.get('previous') or 'none (first report)'}")
    if last.get("fields"):
        print(f"  fields      : {last['fields']}")
    print(f"  output      : {last['out']}")
    if last.get("outs"):
        print(f"                and {Path(last['outs']['th']).name}")
    print(f"  status      : {state}, started {last.get('started', '?')}")
    print("Its answers are the defaults below; for the next report give its workbook as the previous one.\n")


def _validate_cli(a, ap, b_paths):
    single = len(b_paths) == 1 and not b_paths[0].is_dir()
    if not single:
        if a.boundary_layer:
            ap.error("--boundary-layer works only with one boundary file")
        for p in b_paths:
            if not p.exists():
                ap.error(f"--boundary: file or folder not found: {p}")
            if p.is_file() and p.suffix.lower() not in pc.VECTOR_EXTS:
                ap.error(f"--boundary: {p.name} is not a vector file. {pc.FORMAT_HINT}")
    for name, p in ((("boundary", b_paths[0]),) if single else ()) + (("report", Path(pc.clean_path(a.report))),):
        if not p.is_file():
            ap.error(f"--{name}: file not found: {p}")
        if p.suffix.lower() not in pc.VECTOR_EXTS:
            ap.error(f"--{name}: {p.name} is not a vector file. {pc.FORMAT_HINT}")
        try:
            pc.choose_layer(p, getattr(a, name + "_layer"), name, f"--{name}-layer")
        except UserError as e:
            ap.error(f"--{name}: {e}")
    if a.previous:
        p = Path(pc.clean_path(a.previous))
        if not p.is_file():
            ap.error(f"--previous: file not found: {p}")
    if a.fields:
        p = Path(pc.clean_path(a.fields))
        if not p.is_file():
            ap.error(f"--fields: file not found: {p}")
        if p.suffix.lower() not in pc.VECTOR_EXTS:
            ap.error(f"--fields: {p.name} is not a vector file. {pc.FORMAT_HINT}")
    elif a.fields_layer or a.field_id or a.field_columns:
        if not a.previous:
            ap.error("--fields-layer, --field-id and --field-columns need --fields (the field survey layer)")


def split_list(text):
    return [x.strip() for x in str(text).split(",")] if text is not None else []


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--boundary", nargs="+", help="boundary layer (.shp, .gpkg, .geojson or .json); or several files, "
                    "one per level (e.g. region.shp district.shp); or a folder holding them")
    ap.add_argument("--boundary-layer", default=None, help="layer of the boundary file when it has several")
    ap.add_argument("--levels", help="level fields from the largest unit inwards, comma separated: FIELD1,FIELD2 "
                    "(several boundary files: optional, one field per file; left out = found automatically)")
    ap.add_argument("--level-titles", default=None,
                    help="column titles of the levels, comma separated, in the same order (default: the field names)")
    ap.add_argument("--report", help="harvest report of this date (.shp, .gpkg, .geojson or .json)")
    ap.add_argument("--report-layer", default=None, help="layer of the report file when it has several")
    ap.add_argument("--class-field", default=None, help="class field of the report (default: predicted)")
    ap.add_argument("--report-kind", default="auto", choices=("auto",) + KINDS,
                    help="cumulative = the report covers the whole crop again; incremental = it covers only the cane "
                         "that was remaining in the report before (default: auto, told from the area)")
    ap.add_argument("--empty-units", default=None, choices=("keep", "drop"),
                    help="units of the boundary layer without any crop: keep = rows with zeros, so the table has as "
                         "many rows as the boundary layer has units; drop = leave them out (default: keep; a later "
                         "report follows the previous workbook)")
    ap.add_argument("--harvested-code", default=None, help="the class that means harvested when it is not 82 "
                    "(first report of a season; later reports take it from the previous workbook)")
    ap.add_argument("--remaining-code", default=None, help="the class that means remaining cane when it is not 81")
    ap.add_argument("--class-names", default=None, help="names for class codes other than 81 and 82, used in the "
                    "column headers: 282=Cloud,232=Smoke (default: the code itself)")
    ap.add_argument("--date", default=None, help="report date YYYY-MM-DD or DD-MM-YYYY (default: from the file name)")
    ap.add_argument("--previous", default=None, help="workbook this tool wrote for the previous report")
    ap.add_argument("--unit", default=None,
                    help="acres (default), hectares, rai, m2 or km2; with --previous: the previous workbook's unit")
    ap.add_argument("--utm", default=None, help="projected CRS for areas: 47N, 32647 or EPSG:32647 (default: "
                                                "the UTM zone of the data; with --previous: the previous workbook's)")
    ap.add_argument("--allow-non-utm", action="store_true", help="accept a projected CRS that is not a UTM zone")
    ap.add_argument("--out", default=None, help="output .xlsx (default: <report name>_stats.xlsx next to the report)")
    ap.add_argument("--no-pivot", action="store_true", help="leave the real pivot table out (the plain cross-table stays)")
    ap.add_argument("--fields", default=None, help="field survey layer for the sheet 'Field data' (one row per field "
                    "id); may be the boundary file itself, then --levels may be left out (levels = the field id) "
                    "(default: none; a later report of a season that has the sheet uses the layer stored in the "
                    "previous workbook)")
    ap.add_argument("--fields-layer", default=None, help="layer of the field survey file when it has several")
    ap.add_argument("--field-id", default=None, help="column of the field survey layer that holds the field id, or "
                    "two columns GROUP,ID when the id starts again in each group, e.g. mill_name,field_id (default: "
                    "found by the tool when it is clear)")
    ap.add_argument("--field-columns", default=None, help="columns of the field survey layer carried into the sheet, "
                    "comma separated (default: every column with values, without GIS leftovers)")
    ap.add_argument("--language", default=None, help="language of the workbook: en (English), th (Thai) or both "
                    "(two workbooks from one run: <out>_en.xlsx and <out>_th.xlsx; an --out already ending in _en or "
                    "_th is not doubled) (default: English; with --previous: the previous workbook's language, both "
                    "when it was written as one of a pair)")
    ap.add_argument("--decimals", default=None, help=f"decimals shown for every area in the workbook, 0 to "
                    f"{MAX_DECIMALS} (default: {AREA_DECIMALS}; with --previous: as in the previous workbook). Only the "
                    f"display: the cells hold the exact values")
    ap.add_argument("--workers", type=int, default=None, help="threads (default: all cores)")
    ap.add_argument("--ask", action="store_true", help="question-and-answer mode")
    a = ap.parse_args(argv)
    if a.language is not None and language_choice(a.language) is None:
        ap.error(f"--language: use en (English), th (Thai) or both, not {a.language!r}")
    if a.decimals is not None:
        try:
            check_decimals(a.decimals)
        except UserError as e:
            ap.error(f"--decimals: {e}")
    ask = a.ask or len(sys.argv if argv is None else argv) <= (1 if argv is None else 0)
    if ask:
        try:
            last = load_last_run()
            defaults = {}
            ans = next_report(last) if last else None
            if ans is None and last:
                describe_last(last)
                src = last.get("boundary_sources") or []
                b_def = paths_text(src) if src and all(Path(x).exists() for x in src) else \
                    pc._existing(last.get("boundary"))
                defaults = dict(boundary=b_def, report=pc._existing(last.get("report")),
                                levels=last.get("levels"), utm=last.get("utm"), unit=last.get("unit"),
                                out=last.get("out"), class_field=last.get("class_field"),
                                prev_out=last.get("previous"), fields=pc._existing(last.get("fields")),
                                language=last.get("language"))
            if ans is None:
                ans = pc.ask_all(interactive, defaults)
            if ans:
                if a.language is not None:
                    ans["language"] = a.language
                run(**ans, pivot=not a.no_pivot, workers=a.workers, report_kind=a.report_kind,
                    confirm_kind=ask_kind, empty_units=a.empty_units, confirm_empty=ask_empty, decimals=a.decimals)
        except KeyboardInterrupt:
            print("\nStopped.")
        except SystemExit as e:
            print(f"\n{e}" if e.code not in (None, 0) else "\nStopped.")
        except UserError as e:
            print(f"\nERROR: {e}")
        except Exception as e:  # keep the window readable, no traceback for the analyst
            print(f"\nERROR: {type(e).__name__}: {e}")
        try:
            input("\nPress Enter to close")
        except EOFError:
            pass
        return
    if not (a.boundary and a.report):
        ap.error("--boundary and --report are required (or run without arguments for questions)")
    b_paths = as_paths(a.boundary)
    multi = len(b_paths) > 1 or any(p.is_dir() for p in b_paths)
    _validate_cli(a, ap, b_paths)
    fields = split_list(a.levels)
    titles = split_list(a.level_titles) if a.level_titles is not None else []
    if fields and a.level_titles is not None and len(titles) != len(fields):
        ap.error(f"--level-titles has {len(titles)} titles for {len(fields)} levels; give one title per level")
    report = Path(pc.clean_path(a.report))
    if a.date:
        d, hint = parse_date(a.date)
        if d is None:
            ap.error(f"--date: {hint}")
    else:
        found = dates_in_name(report)
        if not found:
            ap.error("--date is needed: the report file name holds no date (e.g. 2026-01-15, 15-01-2026 or 20260115)")
        if len(found) > 1:
            ap.error(f"--date is needed: the report file name holds {len(found)} dates "
                     f"({', '.join(x.isoformat() for x in found)})")
        d = found[0]
    out = Path(pc.clean_path(a.out)) if a.out else report.with_name(report.stem + "_stats.xlsx")
    if out.suffix.lower() != ".xlsx":
        ap.error("--out must end with .xlsx")
    if not out.parent.is_dir():
        ap.error(f"--out: folder does not exist: {out.parent}")
    unit, utm = a.unit, a.utm
    try:
        if a.previous:
            meta, _, _ = read_previous(Path(pc.clean_path(a.previous)))
            unit = unit if unit is not None else meta["unit"]
            utm = utm if utm is not None else meta["crs"]
            if not titles and fields and not multi:
                old = {x["field"]: x.get("title") for x in meta["levels"]}
                titles = [old.get(f) or f for f in fields]
        if unit is not None:
            unit = pc.cli_unit(unit, ap)
        level_titles = titles if titles and not fields else None
        if not titles:
            titles = fields
        levels = [{"field": f, "title": t or f} for f, t in zip(fields, titles)]
        res = run(b_paths if multi else b_paths[0], levels, report, d.isoformat(), out,
                  Path(pc.clean_path(a.previous)) if a.previous else None, utm, unit, a.class_field,
                  a.allow_non_utm, not a.no_pivot, a.boundary_layer, a.report_layer, a.workers,
                  parse_class_names(a.class_names), make_code_map(a.harvested_code, a.remaining_code),
                  a.report_kind, None, a.empty_units, level_titles=level_titles,
                  fields=Path(pc.clean_path(a.fields)) if a.fields else None, fields_layer=a.fields_layer,
                  field_id=a.field_id,
                  field_columns=[c for c in split_list(a.field_columns) if c] if a.field_columns is not None else None,
                  language=a.language, decimals=a.decimals)
        if res and (not res["check_ok"] or not (res.get("fields") or {}).get("check_ok", True)):
            sys.exit(3)
    except UserError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
