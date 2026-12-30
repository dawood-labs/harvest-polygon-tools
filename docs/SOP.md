# SOP: Harvest monitoring tools

## 1. In short
1. Tool 1 (`preprocess_classified.py`) reads a classified raster (1 = cane) and L1. It makes cane polygons (81).
2. You check and edit these polygons in QGIS.
3. Tool 2 (`postprocess_remaining.py`) makes the final layer: 81 Remaining cane, 82 Harvested, 232 Cloud. It checks that the total = L1 area.

Order: raster + L1 -> TOOL 1 -> check in QGIS -> TOOL 2 -> 81 and 82 polygons
4. Tool 3 (`harvest_stats_excel.py`) makes an Excel workbook of areas per boundary unit from one report (part 11).

## 2. Set up once
1. Install Python 3.10 or newer from python.org. Tick "Add Python to PATH".
2. Open "Command Prompt". Run this one command:
```
pip install numpy rasterio shapely pyogrio pyproj openpyxl
```
3. Optional: `pip install psutil`.
4. Test it (you must see a version number, no error):
```
python -c "import numpy, rasterio, shapely, pyogrio, pyproj, openpyxl; print(shapely.__version__)"
```
Shapely 2.0 works; 2.1 or newer is recommended (`pip install -U shapely`).

5. Put ALL .py files in the SAME folder, for example `C:\tools`. Tools 2 and 3 need Tool 1 next to them.
## 3. Before every run
- [ ] Close heavy programs (QGIS projects, many browser tabs). The tool uses almost all free memory.
- [ ] Do not start other heavy work during the run. Charger on. Sleep off.
- [ ] Free disk space on the output drive.
- [ ] The output file is not open in QGIS or ArcMap.

## 4. Tool 1 - make remaining cane
```
cd C:\tools
python preprocess_classified.py
```

Enter keeps the value in [brackets]. Paste paths in any style.
| Question as printed | What you type | Enter gives |
|---|---|---|
| `1) Classified raster (.tif):` | `C:\work\report1\classified.tif` | nothing (first run) |
| `2) L1 layer (.shp / .gpkg / .geojson):` | `D:\data\L1.shp` | nothing (first run) |
| `   Which layer is the L1 [1]:` (only for a .gpkg with several layers) | a number from the list | the first polygon layer |
| `3) Output folder [C:\work\report1]:` | a folder, or a full file path | the raster folder |
| `   Output name [classified_remaining_cane]:` | a name, no extension | raster name + `_remaining_cane` |
| `   Save as:  1) Shapefile (.shp)   2) GeoPackage (.gpkg)   3) GeoJSON (.geojson)  [1]:` | `2` for a very big result | 1 (shapefile) |
| `4) Apply the majority filter? [Y/n]:` | `n` = no filter | yes |
| `   Number of neighbours (4 or 8) [4]:` | `8` | 4 |
| `   Choose number, zone (e.g. 47N) or EPSG code [1]:` | a number, `47N` or `32647` | the suggested zone |
| `6) Unit for areas:` ... `Choose a number or type the name [1]:` | `2`, `hectares`, `ha`, `rai`, `m2`, `km2` | 1 (acres) |
| `7) Remove slivers? [Y/n]:` | `n` = keep all | yes |
| `   Minimum area in acres [0.2]:` | e.g. `0.5` (a big value asks `Use it? [y/N]`) | 0.2 acres |
| `Start? [Y = start, e = edit the answers, c = cancel]:` | `e` (or `n`) = all the questions again, your answers as the defaults; `c` = cancel | start |

Notes:
- A full file path at the folder question works.
- A bad name asks again: `A file name cannot contain : ? (Windows rule). Spaces, - _ ( ) [ ] are fine.`
- Majority filter = smooths the raster. Slivers = tiny polygons (noise).
- Unit: the list is `1) Acres  2) Hectares  3) Rai (Thailand)  4) Square metres  5) Square kilometres`.
  A spelling mistake asks first: `Did you mean Hectares? [Y/n]:`. Other units show the same size as 0.2 acres:
  `   Minimum area in rai [0.506 = 0.2 acres]:`. The number you type is in your unit.
- Projection: the tool lists every UTM zone the raster touches. Number 1 = centre zone. Areas use the ONE zone you pick.
  On a later run you may see `Enter keeps your earlier choice: UTM 47N (EPSG:32647)`. Enter keeps that zone.
- A non-UTM choice (e.g. 3857) asks `Use WGS 84 / Pseudo-Mercator anyway? [y/N]:`. Press Enter (no).
- A far zone asks `UTM zone 36 is 11 zones away from the data centre (zone 47); areas get less accurate far from the zone centre.` Press Enter (no).
- If the output exists: `report2.shp was made by an earlier run of this tool. Replace it? [Y/n]:`.
Read the summary (`Your answers:`) before you press Enter at `Start?`. Something wrong: type `e`, the
questions come again with your answers in `[ ]`; Enter keeps an answer, typing replaces it.

While it runs you see `Machine: ...` and `Plan: ...` lines (processes x threads = tiles done at the same time;
`kept free` = memory left for Windows; `memory mode: desktop` = normal PC).

What you get at the end (shortened, made-up data):
```
==================================== RESULT ====================================
Remaining cane polygons written :     2,258
Total area                      : 3,513.297 acres

How the result was reached                    Polygons      Acres  % of area
  Cane pieces inside L1                          3,000  3,561.810      100.0
  Removed: slivers below 0.2 acres                 742     48.513        1.4
  Removed: numerical noise                           0      0.000        0.0
  Written to the output                          2,258  3,513.297       98.6

Cane (class 81) from the raster to the file      Acres  % of cane
  In the raster, inside L1                   3,509.226      100.0
  After the majority filter                  3,561.810      101.5
  Written, after the minimum size            3,513.297      100.1

Geometry check (the saved file was read back, 0.1 s)
  Single polygons                                2,258         OK
  Invalid (GEOS rules)                               0         OK
  Overlapping pairs                                  0         OK
  Repaired before saving                             0
...
RESULT: OK
```

- `Written to the output` = what is in your file. Write these numbers in your report.
- `% of area` = share of the first row. Removed + written = 100 % (rounding can give 99.9 or 100.1).
- `Cane (class 81) from the raster to the file` = how much cane the filter and the minimum size took away. More than 10 % gives a `WARNING:`.
- `Area notes` = why two area numbers can differ a little (rounding, map). This is not an error; see part 9.
- Geometry check: the tool reads the saved file again. Every row must say `OK`. `CHECK` comes with a `WARNING:` line. Send a screenshot.
- Fields: `predicted` (81) and ONE area field: `area_ac` (acres), `area_ha`, `area_rai`, `area_m2` or `area_km2`. Coordinate system: WGS 84.
## 5. Check in QGIS
1. Open the Tool 1 file in QGIS with the raster or an image.
2. Edit by hand if needed. Save the layer as a file. Close it in QGIS.

## 6. Tool 2 - remaining cane and harvested
```
python postprocess_remaining.py
```

| Question as printed | What you type | Enter gives |
|---|---|---|
| `1) Checked remaining-cane layer (FINAL, .shp / .gpkg / .geojson):` | your checked file | nothing (first run) |
| `2) L1 layer (.shp / .gpkg / .geojson):` | the same L1 as in Tool 1 | nothing (first run) |
| `3) Output folder [...]:` | a folder, or a full file path | the checked file folder |
| `   Output name [checked_harvest_final]:` | a name, no extension | checked name + `_harvest_final` |
| `   Save as: ... 3) GeoJSON (.geojson)  [1]:` | `2` = GeoPackage, `3` = GeoJSON | 1 (shapefile) |
| `4) Projection used to calculate areas ...` | as in Tool 1 | the suggested zone |
| `5) Unit for areas:` ... `Choose a number or type the name [1]:` | as in Tool 1 | 1 (acres) |
| `6) Turn small harvested pieces that touch remaining cane into remaining cane? [Y/n]:` | `n` = keep all as 82 | yes |
| `   Largest piece size in hectares (pieces <= this size change) [0.081 = 0.2 acres]:` | e.g. `0.2` | 0.2 acres |
| `7) Previous report: ...` then `   Previous report result (.shp / .gpkg / .geojson, or none) [none]:` | report 1: `none`; report 2, 3 ...: the file Tool 2 wrote for the report before | the report before, when the date in its name shows it (the question shows the file in `[ ]`). `(y, n or a path)`: type `y` = use the file your last run wrote, `n` = none, or a path; Enter asks again |
| `8) Cloud polygons of this report: ...` then `   Cloud file (.shp / .gpkg / .geojson, or none) [none]:` | the file with the polygons you drew around the clouds | no cloud |
| `Start? [Y = start, e = edit the answers, c = cancel]:` | `e` (or `n`) = all the questions again, your answers as the defaults; `c` = cancel | start |

Tool 2 always writes all classes (81, 82, and 232 when you give a cloud file).

**Cloud.** Draw polygons around the clouds in QGIS and give the file at question 8. No attributes are needed.
Give only cloud polygons: every polygon of the file counts as cloud. From a harvest report only the polygons of class 232 are used; a report without 232 stops the run.
Under the cloud: what was harvested in the previous report stays 82; everything else becomes 232. Outside the cloud nothing changes.

**Report 2, 3 ...: always give the previous report at question 7.** Reports are cumulative: what was harvested
(82) stays harvested. Put the date in every file name, for example `final_2026-01-15.shp`; the tool then finds the report before by itself. Without the previous report, a small harvested piece of the report before can become
remaining cane again (the sliver rule), and the statistics show a negative harvest. With it, every part of this
run's remaining cane that was 82 in the previous report becomes 82 again. The total still equals L1.
A wrong 82 in the previous report is carried forward: the tool never corrects a delivered report.

Use the same L1, zone and unit as in Tool 1. The end of the run (shortened, made-up data):

```
==================================== RESULT ====================================
Class                        Polygons      Acres  % of area
  81  Remaining cane            2,256  3,589.637       61.7
  82  Harvested                 2,203  2,226.718       38.3
  Total (81 + 82)               4,459  5,816.355      100.0

Area check (81 + 82 must equal L1)
  L1 total                             5,816.355
  Class 81 (remaining cane)            3,589.637
  Class 82 (harvested)                 2,226.718
  Final total (81 + 82)                5,816.355
  Difference                               0.000  (0.0000 %)  EQUAL

Small harvested pieces (rule: 0.2 acres or smaller AND touching remaining cane)
  Changed to remaining cane     1,044     76.340  (1.3 % of L1)
```

- `Area notes` = why two area numbers can differ a little (rounding, map, overlaps in L1). This is not an error; see part 9.
- Area check must say `EQUAL`. If it says `NOT EQUAL`, do not use the file. Send a screenshot.
- Rule check (with a previous report or a cloud): every row must be 0 and say `OK`. The rows are: harvested before but not
  harvested now; under the cloud but not 232; 232 outside the cloud you drew.
- Small harvested pieces: small 82 pieces that touch 81 become 81. The row shows how many, and their share of L1.
- Previous report (report 2, 3 ... only): the section `Previous report (its harvested area stays harvested)` shows
  the harvested area of the previous report on this L1, and in the row `Remaining in this run, made harvested` how much of it
  came out as remaining cane in this run and is harvested (82) again. `Settings used` names the previous file.
- The `Geometry check` section is the same as in Tool 1.

## 7. Run again
Start the same tool. You see `A previous run was found:` and the old answers.
The first line says which folder the memory belongs to. Each folder with its own copy of the scripts has its own memory.
Then: `Continue the last run with these settings? [Y/n]:`
| You want to ... | Do this | What happens |
|---|---|---|
| Continue after a stop, power cut or Ctrl+C | Enter at `Continue ...` | Finished work is reused: `resuming: 40 of 120 tiles already done` |
| Same settings, run was finished | Enter at `Continue ...` | `The output ... was already up to date for these settings; nothing was written again.` |
| Change only sliver size, projection, unit or format | `n`, then Enter on all, change one value | Only the last step runs, in seconds: `Setting changed: unit (acres -> hectares). Only the last step runs again.` |
| Add or change the previous report (Tool 2) | `n`, then Enter on all, change question 7 | `A previous report is now used. Only the previous-report step and the writing run again.` |
| Add or change the cloud file (Tool 2) | `n`, then Enter on all, change question 8 | Only the cloud step and the writing run again |
| Change only the output name | `n`, then type the new name | `Reusing saved work from <folder>` |
| Change the filter (Tool 1) | `n`, then change the filter answer | `Setting changed: number of neighbours (4 -> 8). Tiles must be recomputed.` then `Discard them and recompute? [Y/n]:` Enter = yes |
| Raster, L1 or checked file changed | Run again | `The file ... was modified since the last run (...). Tiles must be recomputed.` (Tool 2: `Inputs changed since the saved overlay: ...`) |
| Tool file is newer | Run again | `This work folder was made by an older version of the tool; its saved tiles cannot be reused.` |
| Start completely fresh | Delete the `<output name>_work` folder, then run | Everything is computed again |
After `n`, every question shows your old answer in [brackets].

## 8. Messages
The last line tells you if you can use the file: `RESULT: OK` = yes. `RESULT: OK WITH WARNINGS` = read the WARNING lines first. `RESULT: NOT OK: ...` = do not use it.
`FIXED: ... -> ...` = the tool found a problem in an input and solved it. The result is right; nothing to do.
`WARNING: ...` = the tool went on but is not sure. Check what the line says. `ERROR: ...` = the tool stopped; the line says what to give.

| Message (short) | Meaning | Do this |
|---|---|---|
| `File not found: nofile.tif. Paste the full path of the raster.` | Wrong path | Paste the right path |
| `A file name cannot contain ...` | Bad character in the name | Type the name again |
| `The L1 layer has no coordinate system (.prj missing).` | L1 has no .prj | Fix it in QGIS. Answer `y` only if sure. Enter stops the run |
| `Please answer y or n.` / `Not understood. Type a list number, a zone like 47N, or an EPSG code like 32647.` / `Type a number, e.g. 0.2.` / `Type a number from 1 to 5 or a unit name, e.g. acres, hectares, rai.` | Wrong answer | Answer again |
| `The L1 layer must be a vector file. Use a Shapefile (.shp), a GeoPackage (.gpkg) or a GeoJSON file (.geojson / .json).` | Wrong file type | Paste a .shp, .gpkg or .geojson file |
| `FIXED: L1: shapes with problems -> 12 invalid polygons repaired (area unchanged).` | The layer had broken shapes; the tool fixed or skipped them | Nothing. Fix the layer in QGIS if the counts are big |
| `WARNING: the saved file has geometry problems the tool could not repair: ...` | Rare. The file is saved anyway | Send a screenshot |
| `ERROR: preprocess_classified.py was not found. Put preprocess_classified.py in the same folder as this file.` | Tool 2 is alone in its folder | Put all three .py files together |
| `ERROR: python package 'rasterio' is missing. Install it with: pip install rasterio ...` | Package missing | Run the pip command |
| `WARNING: X is version 18 but Y is version 17. Copy all three files again` / `... has no version number ...` | The scripts are not from the same set | Copy all three .py files again |
| `NOTE: shapely 2.0.6 has no ...` | An older package; the tool uses another way | Nothing. Better: `pip install -U shapely` |
| `ERROR: ... is damaged or was not copied completely (...)` | A file is cut off or mixed with another version | Copy all files of the layer again |
| `WARNING: ... looks shifted by about 10 m to the east against the L1 ...` | The layer was moved, or has a wrong datum. The line comes from 5 m on | Compare both layers in QGIS |
| `WARNING: 1 polygon of ... lies very far from all the others ...` | A stray polygon | Delete it in QGIS if it is a mistake |
| `WARNING: 2 rows of ... have no shape but an area of 3.200 acres ...` | Land was lost when the layer was made | Get the layer again |
| `WARNING: the input X was changed while the tool was running. Run it again` | Someone saved or copied the file during the run | Run again |
| `ERROR: ... is in use by a run on another computer (...)` | Two computers use the same output name | Wait, or use another name |
| `FIXED: ... of L1 had no polygon in the saved layer -> ...` / `... counted twice ... -> cut` | The tool repaired its own file and measured it again | Nothing when the last line is OK |
| `FIXED: the output X is open in another program -> the result is written as X_new_...` | File open in QGIS/ArcMap/Excel | Use the new file |
| `ERROR: the raster X has no cell with the value 1. Values found: ...` | Cane has another number in this raster, or it is the wrong raster | Say which value is cane with `--cane-value`, or give the right raster |
| `ERROR: the raster X holds 212 different values ...` / `... decimal numbers ...` | It is an image or a probability | Give the classified raster |
| `WARNING: the raster says ... UTM zone 48N ... and the L1 X says ... 47N ... L1 is trusted ...` (the same for the cloud file) | One of the two files has a wrong UTM zone. The tool went on with the zone of L1. `They also name two datums ...` = each file keeps its own | Look at the result on a map. If it lies in the wrong place, correct the zone of L1 in QGIS and run again |
| `ERROR: the raster ...` does not touch L1 in any zone | The two files are of two areas | Give the raster and the L1 of one area |
| `WARNING: ... ALL AREAS ARE TOO LARGE by about a factor ...` | The UTM zone lies far from the data | Use the zone named in the line. If a file says the far zone, correct it in QGIS |
| `WARNING: the raster has 2 bands; band 1 is used. ... band 2 looks like a class map ...` | Band 1 holds only 0 and 1, band 2 holds several classes | If band 2 is the class map, save it as its own file and give its cane value with `--cane-value`. Else nothing |
| `ERROR: the raster X has 2 bands. ... band 2 holds only 0, 1: that can be the cane or only a map of valid data ...` | The tool cannot know which band is the cane | Save the class band as its own file in QGIS and give that one |
| `WARNING: band 4 of the raster is marked as transparency but does not look like one ...` | The file format calls band 4 transparency, but it holds other values than 0 and 255. It is not used | Nothing, when band 1 is the class map. If 0 in band 4 means no image, save band 1 as its own file with a no-data value there |
| `NOTE: band 4 of the raster is its transparency ...` | Cells where it is 0 have no image | Nothing. If band 4 is something else, save band 1 as its own file |
| `FIXED: the raster X has no coordinate system -> ... is used` | The raster was taken as WGS 84, or in the system of L1, because it then lies on L1 | Look at the result once on a map |
| `ERROR: the raster X has no coordinate system ...` | The tool could not find out where the raster lies | Assign its projection in QGIS |
| `FIXED: the raster marks its cane value 1 as "no data" -> ...` | A wrong setting in the raster file | Compare the acres in the line with what you expect |
| `FIXED: ... cells at the border of L1 had no class because the raster was clipped along L1 ... -> each took the class of the cell beside it: ... acres more remaining cane.` | The clip drops a cell when its centre lies outside L1. The thin strip that was left would have counted as harvested | Nothing |
| `WARNING: ... acres of L1 (... %) lie outside the raster ...` | The image does not cover all fields | Get a raster of the whole area, or draw that land as cloud for Tool 2 |
| `WARNING: ... have no image data ... unless its cloud file covers it ...` | Holes in the image (cloud, missing strip); this land will count as harvested | If it was cloud, draw it as cloud for question 8 of Tool 2 |
| `NOTE: ... acres of L1 (... %) have the value 0 in the raster ...` | 0 may be land without image; the raster does not say so | If 0 means no image, run again with `--nodata 0`. Else nothing |
| `WARNING: filter and minimum size removed ... acres of cane ...` | Thin or small cane was lost | Look at it in QGIS; run again without the filter if it is real cane |
| `WARNING: this is the same raster as in the run of ...` (a `NOTE` when a setting changed too) | You used this raster before | For a new report give the new raster; else nothing |
| `WARNING: the minimum size removed ... acres of cane ...` | Many small pieces of cane were lost | Look at it in QGIS; run again and keep the slivers if it is real cane |
| `FIXED: ... has no coordinate system (.prj missing) -> taken as WGS 84 ...` | The layer does not say its system. WGS 84 is the usual one, and it puts the layer on the other inputs | Look at the result once in QGIS |
| `... -> taken in the system of L1: ...` | L1 is in an older system, and only in that system does the layer lie on L1 | Look at the result once in QGIS |
| `WARNING: the place of ... is not certain: it has no coordinate system ... It is read in ..., where ... % of it lies on L1; in ..., about ... m away, ... % of it would lie on L1 ...` | Two systems are possible. The first one was used | Look at the result once on a map. If it is moved, save the layer again with its own coordinate system (.prj) and run again |
| `... is damaged or was not copied completely (...)` | The file was cut off while it was copied; parts of it are empty | Copy all its files again |
| `ERROR: ... row 12 of the .dbf is not complete ...` / `the last row of the .dbf is not complete` | The table was cut off while it was copied | Copy all files of the layer again |
| `WARNING: ... row 12 of its table has no number in ...` | One row has no number there; perhaps the copy is not complete | Compare the row with the original layer |
| `FIXED: ... was not closed well: a program stopped while it was saving (there is a -journal file) ...` | The layer is read as it was before that last change | If the change is needed, open the file in QGIS and make it again |
| `WARNING: the end of the raster is empty from row 5,000 on ...` | The file may be cut off | Compare the file with its source; copy it again if they differ |
| `WARNING: 1 polygon ... has a corner that is not a number (row 12, near x ..., y ...) ...` | The outline is broken; its land is left out, and the line says what that means | Draw this polygon again in QGIS |
| `FIXED: the names in the ... were read with the wrong code page -> read as Thai ...` / `... -> read as UTF-8 (... names)` | The file said a wrong code page or none; the letters are right now | Nothing |
| `FIXED: ... has latitude and longitude exchanged -> they were put in order` | The layer had x and y the wrong way round | Nothing now; save that layer the right way when you can |
| `ERROR: ... has latitude and longitude exchanged ...` | The tool could not put it in order | Save the layer again with the longitude as x |
| `WARNING: the .cpg file of ... says 'UTF-16', which can be the code page of no shapefile ...` | A wrong .cpg file; it is not used | Check the names in the result |
| `WARNING: the names in the ... may be read with the wrong letters ...` / `... names in the ... cannot be read ...` / `the .cpg file of ... says '...', which is no code page that is known here` | The tool cannot know which letters are meant. Nothing was changed | Check the names in the result. If they are wrong, save the layer again as UTF-8 |
| `WARNING: ...: the repair changed the area of 2 shapes ...` | An outline crosses itself or holes overlap; the tool cannot know what was meant | Look at the places in the line and correct the layer in QGIS |
| `WARNING: no previous report was given (--previous): ...` | Harvested area may come back as remaining cane | Right for report 1 only. Else run again with question 7 |
| `WARNING: no cloud file was given (--cloud) ...` | Land under a cloud would be counted as harvested | Right when the image has no cloud. Else run again with question 8 |
| `WARNING: new harvest is ... % of the standing cane ...` | More was harvested than usual; often a cloud file was left out | Look at the places in the line, or open `check_new_harvest.gpkg` in the work folder |
| `WARNING: nothing was harvested since the last report ...` | The checked layer may be the one of the last report | Check the date of the checked layer |
| `FIXED: ... of class 82 in FINAL ...` | The checked layer has harvested rows | Nothing: they stay harvested |
| `FIXED: ... of class 232 in FINAL ...` | The checked layer has cloud rows | Nothing: they are used as cloud |
| `WARNING: ... another class ...` (FINAL) | The checked layer has rows of other classes; they count as remaining cane | Check these rows |
| `WARNING: the FINAL layer covers more land than L1 ...` | The two files may have been given the wrong way round, or L1 was made smaller. The tool uses them as you gave them | Check questions 1 and 2. If they were exchanged, run again the other way round |
| `FIXED: ... harvested before came out as remaining cane ...` | Old harvest was drawn or classified as cane | Nothing; look at the places if you like (`check_harvested_before.gpkg` in the work folder) |
| `ERROR: ... has no polygons ...` / `ERROR: ... does not cover any part of L1 ...` (FINAL) | Everything would come out as harvested | Give the checked layer; if really all cane is cut, answer `y` (or add `--all-harvested`) |
| `ERROR: ... are the same file ...` | FINAL is the L1 layer or a copy of it | Give the checked remaining-cane layer |
| `ERROR: the previous report ... has no harvested land (82) ...` | It is a remaining-cane layer | Give the final result of the report before |
| `ERROR: the previous report ... has no class 81, 82 or 232: it is not a harvest report ...` | It is a crop layer, not a report | Give the final result of the report before |
| `WARNING: ... polygons ... of the FINAL layer are 82 or 232 in the field '...', which is not used ...` | The classes may stand in a field the tool is not sure about; these polygons count as remaining cane | If that is wrong, put the classes into the field `predicted`, or add `--class-field` with the name of the field, and run again |
| `FIXED: ... has no field 'predicted' -> its field '...' is used: it holds only classes` | The classes stand in a field named class, gridcode, label or the like | Look at the name of the field once |
| `WARNING: the field 'predicted' of ... holds no class. Its field '...' is used ...` | `predicted` is empty; the only other class field is used | Check that it is the class of the report |
| `ERROR: ... has no field 'predicted', and its fields ... and ... hold different classes ...` | Two fields say different classes | Delete the wrong one, or name the right one with `--class-field` |
| `WARNING: the cloud file ... looks like a harvest report ...` | Its class field holds 81 or 82 beside other values. All its polygons are taken as cloud | If it is a report, give only its polygons of class 232 |
| `WARNING: the field '...' of the L1 layer ... holds the classes of a harvest report ...` | L1 may be the last report; the field is not used | If L1 is a report, add `--class-field` with the name of the field, or give the report before at question 7 |
| `WARNING: the field '...' (--class-field) of the L1 layer ... also holds other values than 81, 82 and 232 ...` | In L1 this field is something else, for example a field number. L1 is not read as a harvest report | Nothing, if L1 is not a report. If land was harvested before, give the report before at question 7 |
| `WARNING: the field '...' of the cloud file ... looks like the class of a harvest report ...` | The file may be cut out of a report. All its polygons are taken as cloud | If only some of them are cloud, add `--class-field` with the name of the field, or delete the others |
| `WARNING: the polygons of the cloud file ... have different values in its field '...' ...` | The file may also hold the clear ground (for example value 0). All its polygons count as cloud | Delete the polygons that are not cloud |
| `ERROR: the field 'predicted' of the layer ... holds no class, and its fields ... do ...` | `predicted` is empty, and two or more other fields hold classes | Add `--class-field` with the right name, or copy that field into `predicted` |
| `WARNING: the field 'predicted' of ... holds no class, so all of it counts as remaining cane. Its field ... holds 82 or 232 ...` | The classes may stand in the field that is named; it is not used | If it is the class, run again with `--class-field` and its name |
| `WARNING: ... of the L1 layer ... have the class 82 ... so this 82 is not used ...` | A left-over class in L1 | If this land was harvested before, give the report before at question 7 |
| `WARNING: the previous report has no harvested (82) polygons ...` | Nothing was harvested until then, or it is a wrong file | Check it is the final result of the report before |
| `WARNING: the previous report is not equal to this L1 ...` | L1 was changed since that report; the line gives the area added and removed | Nothing, if L1 was changed on purpose |
| `WARNING: ... a later one exists ...` / `... is not earlier than this one ...` | A wrong report was given as the previous one | Give the report before, or all earlier reports |
| `ERROR: the previous report ... is ... days older than this one ...` / `... than the report after it ...: its harvested land belongs to another season ...` | More than 240 days lie between two reports that follow each other | Give the previous reports of this season; for the first report of a season give `none` |
| `WARNING: the previous report ... is ... days older ..., so its harvested land can belong to another season. That is not certain ...` | A date in a file name can be read in two ways (01-12-2026), or a report has no date in its name | Same season: nothing. Other season: leave that report out. Best: names with the year first, `2026-01-12` |
| `WARNING: the previous report covers other land than this L1, although the two are of the same size ...` | Part of L1 was not in that report, so its harvest before is not known | Check that it is the previous report of this area |
| `NOTE: L1 is equal to what was not harvested in the previous report ...` | An incremental report | Nothing, if that is how you work |
| `WARNING: the cloud does not touch L1 ...` / `the cloud covers ... %` | Maybe a wrong cloud file | Check the cloud file |
| `ERROR: the cloud file ... is a copy of ...` / `... is the remaining-cane layer itself ...` | Question 8 got one of the other files | Give the file with the cloud polygons |
| `WARNING: ... acres of the remaining cane (... %) become cloud (232) ...` | A very big cloud, or a wrong cloud file | Check that it is the cloud file of this report |
| `FIXED: the cloud file ... is a harvest report ... -> only its ... cloud polygons (232) are used` | A report was given as the cloud file | Nothing, when its 232 is the cloud of this report |
| `ERROR: the cloud file ... is a harvest report without cloud ...` | It holds 81 or 82 and no 232 | Give the cloud polygons, or `none` |
| `ERROR: the cloud file ... is a harvest report, and its fields ... hold different classes ...` | Two fields mark different polygons as cloud | Name the right field with `--class-field` |
| `not enough disk space next to the output: ...` | Disk is full | Press Enter at `Choose another output path?` and pick another drive |
| `tile ... does not fit in memory even when split; ...` | Not enough memory | Close programs. Run again |
| `ERROR: ... has no field 'predicted' with the classes 81, 82 and 232 ... --class-field NAME ...` | The file has no class field the tool knows | Give the file Tool 2 wrote for the report before. If the classes stand in another field, add `--class-field` with its name |
| `FIXED: the output ... would replace the previous report -> ...` | The new output has the same name as an input | Use the new name in the line |
| `ERROR: the previous report and the L1 layer do not cover the same place ...` / `ERROR: no polygon of the previous report ... lies on this L1 ...` | The previous report is of another area | Give the previous report of this area |
| `ERROR: only ... of the previous report ... lie on this L1 ...: it is the report of another area ...` | Less than 5 % is shared | Give the previous report of this area |
| `WARNING: only ... of the previous report ... lie on this L1 ...` | Less than half is shared | Check that it is a report of this area |
| `WARNING: no harvested polygon of the previous report lies on this L1 ...` | Its harvested land lies outside this L1 | Check it is the right file |
| `Other classes of the previous report are not used (class: polygons - 232: 586, ...)` | Cloud or no-data polygons in the previous report | Nothing: only 82 counts as harvested |

| `ERROR: there is not enough memory for this run ...` / `ERROR: the disk is full ...` | The computer, not your files | Close programs or free some space, then run again |
| `ERROR: a file cannot be opened or written (...)` | No permission, or the file is open in another program | Close it there, or choose another folder |
| `ERROR: the run stopped on an unexpected error (...)` | A problem the tool does not know | Send a screenshot and the file named in `The details for support are in ...` |
| `ERROR: ... the name of the output is too long ...` | The disk cannot hold such a long name | Type a shorter name |

### Edited the final layer by hand? Check it
Run `python postprocess_remaining.py --check final.shp --l1 L1.shp --previous previous_final.shp --cloud cloud.shp` (leave out `--previous` / `--cloud` when there was none).
Your layer is not changed. If something could be repaired, the copy `final_checked.shp` is the one to use; it keeps all your fields. When that name is used already, the copy is `final_checked_2.shp`; the last block of the result shows its place.
`FIXED: the area column ... does not fit the shapes ...` = the areas were measured again in the copy. `WARNING: ... of class 232 lie outside the cloud polygons ...` = they were drawn after the run; look at these places. The class is not changed. The same line as a `NOTE` = the work folder of the run is gone, so the tool cannot know it: right when your checked layer had cloud rows (232).
`FIXED: ... are covered twice by polygons that overlap -> cut ...` = land was in two polygons. The line gives the acres for each pair of classes and the class they got: harvested in the previous report = 82, under the cloud = 232, else 81 before 82.
`WARNING: ... drawn as harvested (82) and as remaining cane (81) at the same time count as remaining cane (81) ...` = look at the places. If the land was harvested, cut it out of the 81 polygon in QGIS and check again.
`WARNING: ... drawn as cloud (232) and as ... at the same time ... no cloud file was given ...` = give the cloud file and check again.
`WARNING: the check may need about ... of memory ...` = close other programs. A very large layer (about 250,000 polygons) takes 2 to 4 minutes and 8 to 9 GB with `--workers 6`. `--max-memory-gb` and `--workers` work here too.
`WARNING: ... polygons of the layer ... have nothing in the field 'predicted': they count as remaining cane (81)` = as in a normal run. If they were harvested, write 82 and check again.
A cloud drawn as a big box is now cut exactly where you drew it. A layer made earlier with such a cloud can show the line about class 232 outside the cloud: run Tool 2 again.
`NOT OK` with places = look at these places in QGIS, draw or delete there, and check again.

## 9. Good to know
- Saved work: the folder `<output name>_work` sits next to each output (size is in the RESULT). Delete it when no run is active; `--clean` does it for you.
- Working on many areas? Make one folder per area and copy all three .py files into each. Each folder remembers its own last run.
- The last-run memory is in the hidden folder `.harvest_tools` next to the scripts. If that folder cannot be written, your home folder is used and a NOTE tells you.
- Tool 1 saves a copy of the prepared L1 in your home folder (shared by all areas): `.preprocess_classified\l1_prepared` (max 2 GB, safe to delete).
- Areas are calculated in ONE UTM zone, the one you choose. Use the same zone for every report.
- Units: 1 acre = 4,046.85642 m2, 1 hectare = 10,000 m2, 1 rai = 1,600 m2. Pick one unit and keep it for every report.
- Formats: in and out, .shp, .gpkg and .geojson all work. A .geojson is about 2.5 times bigger than a .shp. A shapefile cannot be bigger than 2 GB: use GeoPackage for very big results.
- To copy the old workflow: answer `n` to the filter and `n` to slivers in Tool 1, then use the 0.2 acre rule in Tool 2 (the default).
  Areas the analyst added by hand come only from your QGIS check.
- The result does not depend on the computer: every machine gives the same polygons and acres.
- Limits: the 8-neighbour filter and the outer row of the raster are not checked against ArcMap. With under about 2 GB free memory, the tool may use a little more than planned.
- If something goes wrong, send a screenshot of the whole window.

### Why two area numbers can differ a little (not an error)

The tools say most of these themselves, in the result block: Tools 1 and 2 after the area check, Tool 3 at the end.

```
Area notes (why two area numbers can differ a little; none of this is an error)
  Total with all decimals: 28.466540 acres.
  The field area_ac adds up to 28.466: rounding each of the 29 polygons to 3
    decimals changes the total by -0.001 (never more than 0.015).
  In an Excel with 2 decimals the same total reads 28.47.
  Measured on the flat map of UTM zone 31N. On the ellipsoid (for example QGIS
    $area) the same polygons give about 28.489 (+0.023, +0.08 %).
```

| Reason | Usual size |
|---|---|
| Rounding in the layer: every polygon has 3 decimals (m2: 1, km2: 6) | at most 0.0005 per polygon; 100,000 polygons: at most 50, in practice well below 1 |
| Rounding in Excel: 2 decimals are shown, the cells hold all of them | at most 0.005 per row that is added by hand |
| Flat map (UTM) against the ellipsoid (QGIS `$area`) | flat is 0.08 % smaller in the middle of the zone and up to 0.2 % larger at its edge |
| Another UTM zone | about 0.2 to 2.5 % in the zone next to the right one, more farther away; use one zone for every report |
| Unit factors: 1 acre = 4046.8564224 m2, 1 rai = 1,600 m2, 1 hectare = 10,000 m2 | 4047 instead of 4046.8564224: 0.004 % |
| L1 polygons that overlap are counted once | the shared land; the line `L1 polygons overlap; adding them one by one gives ...` |
| Shapes that cross themselves are repaired | mostly 0; a change above 1 m2 is a WARNING with the place |
| Pieces under 0.01 m2 are dropped | a few hundredths of an acre, also in very big layers |
| An area field made by other software, in another coordinate system, or before the shapes were edited | often 0.1 to 1 %; the line `Field area_ac of the ... adds up to ...` (only area_ac, area_ha, area_rai, area_m2, area_km2 are looked at) |
| Crop outside the boundary units (Tool 3) | the line `... of crop lie outside every boundary unit`; it is in the total, but in no unit |

The checks (`EQUAL`, `OK`) and the WARNING lines compare areas with all decimals, so rounding never causes one. When a
difference shows, one line says that rounding explains none of it. Under `EQUAL` it also says that the difference is inside the
allowed limit. When an area check failed, the title of the notes is `Area notes (what rounding and the way of measuring can and cannot explain)`.
`NOT EQUAL` is never one of the reasons above: do not use that file.

## 10. Without questions
```
python preprocess_classified.py --raster C:\work\report1\classified.tif --l1 D:\data\L1.shp --out C:\work\report1\remaining_cane.shp --min-acres 0.2 --utm 47N --neighbors 4
python postprocess_remaining.py --final C:\work\report1\checked.shp --l1 D:\data\L1.shp --out C:\work\report1\final.shp --sliver-acres 0.2 --utm 47N
python postprocess_remaining.py --final C:\work\report1\checked.gpkg --l1 D:\data\L1.gpkg --l1-layer fields --out C:\work\report1\final.geojson --unit rai --utm 47N
python postprocess_remaining.py --final C:\work\report2\checked.shp --l1 D:\data\L1.shp --out C:\work\report2\final.shp --utm 47N --previous C:\work\report1\final.shp --cloud C:\work\report2\cloud.shp
```
The last line is report 2: `--cloud` only when there is cloud; `--previous` is the result of report 1 (`--previous-layer NAME` for a GeoPackage with several layers).
`--min-acres` / `--sliver-acres` are always acres. `--min-area` / `--sliver-area` are in the `--unit`. Exit code 3 = the geometry check found a problem. Tool 2: 4 = NOT EQUAL to L1, 5 = the rule check failed. Tool 3: 3 = area check.

## 11. Tool 3 - statistics workbook

**Second and later reports of a season: the short way.** The tool remembers its last run per script folder.
When that run finished and its workbook is still there, it shows the season (workbook, reports so far, boundary,
levels, projection, unit) and asks `Add the next report to this season? [Y/n]`. Press Enter and it asks only:

| Question | What you type | Enter gives |
|---|---|---|
| `1) Harvest report layer of the new date` | the new report | - |
| `2) Report date` | - | the date in the file name |
| `   Name for class ...` (only for a class other than 81 and 82) | a name | the code, or the name used before |
| `3) Output folder` and `Output name` | - | next to the report, `<report name>_stats` |
| `4) Language of the workbook: 1) English   2) Thai   3) Both ...` | `1`, `2` or `3` | the language of the previous workbook (`3` when the last run made both) |

Everything else comes from the previous workbook. The tool never asks what has only one possible answer: with
two fields and two levels it takes the field that is left for level 2 and asks only its title; and when the levels
are typed from many values to few it offers the right order. Type `n` to answer all the questions again (new season, other
boundary). Keep one copy of the scripts per mill folder: each copy remembers its own season.
```
python harvest_stats_excel.py
```

| Question as printed | What you type | Enter gives |
|---|---|---|
| `1) Boundary layer (.shp / .gpkg / .geojson; several files, one per level, or a folder also work):` | your boundary file; or one file per level separated by `;` (drag-and-drop works); or the folder that holds them | the last one |
| `   This layer looks like a field survey (1,250 fields, id: mill_name + field_id).` then `   Make the field-wise workbook, one row per field? [Y/n]:` (only for a field survey given here: 200 or more polygons, median under 0.5 km2) | Enter = one row per field (levels = the field id; the same file makes the `Field data` sheet, question 5b is skipped); `n` = the level questions below | yes |
| (the tool lists the fields: `1) name_2 (8 values, e.g. ..., ...)`) | - | - |
| `2) How many levels do you want statistics for? [1]:` (a level is a column whose values make the rows, e.g. province, district; not every column) | e.g. `2` (more than 6 is asked again) | 1 |
| `   Field for level 1 (the largest areas):` | a list number or a field name | the last one |
| `   Column title for this level [name_2]:` | a nicer title, e.g. `Area` | the field name |
| `   Field for level 2 (inside level 1):` | a list number or a field name | the last one |
| `3) Harvest report layer of this date (.shp / .gpkg / .geojson):` | the report | the last one |
| `   Class field:` (only when there is no `predicted`) | a list number or a field name | - |
| `4) Report date (YYYY-MM-DD or DD-MM-YYYY) [2026-01-12]:` | Enter, or the date | the date in the file name |
| `5) Workbook of the previous report (Enter = this is the first report):` | the workbook of the report before | first report |
| `5) Workbook of the previous report (type 0 if this is the first report) [...]:` | Enter = the last workbook; `0` = first report | the last workbook |
| `5b) Field survey layer for a field-wise sheet (Enter = none):` | the field survey file, for the sheet `Field data` | none |
| `   Field id column: field_id` (or `Field id columns: mill_name + field_id`; when not clear, `Column with the field id:`) | a list number or a column name; two of them (e.g. `3,7`) when the id starts again in each mill or group; `0` = each polygon is one field | - |
| `   Columns carried into the sheet (16): ...` then `Enter = keep these, or type the names to leave out` | Enter, or names separated by commas | keep all |
| `   Name for class 282 [282]:` (only when the report holds a class other than 81 and 82) | a name, e.g. `No Data` | the code; `Cloud` for 232 (or the name used before) |
| `6) Projection ...` and `Unit for areas:` | as in Tools 1 and 2 | the previous workbook's (another unit is converted; the projection of the season is kept) |
| `7) Output folder [...]:` / `   Output name (saved as .xlsx) [...]:` | a folder / a name | report folder / report name + `_stats` |
| `8) Language of the workbook: 1) English   2) Thai   3) Both ...` | `1` = English, `2` = Thai, `3` = both (two files) | the previous workbook's language, else English (`3` when the last run made both) |
| `Start? [Y = start, e = edit the answers, c = cancel]:` | `e` (or `n`) = all the questions again, your answers as the defaults; `c` = cancel | start |

**One file per level (no join in QGIS needed).** If your levels are separate files (e.g. region 1 polygon,
province 4, district 20, subdistrict 90), give all of them at question 1, or their folder. The tool does not ask
how many levels or which field; it shows one summary:

```
   Levels found: Region (1 polygon) > Province (4) > District (20) > Subdistrict (90)
   Files used: region.shp (field Region); province.shp (field Province); ...
   Skipped: report_2026-01-12.shp (the harvest report)
   Every unit lies inside one bigger unit.
   Is this right? [Y = yes, e = change]:
```

| Line | Meaning |
|---|---|
| `Levels found` | largest level first (the file with the fewest polygons), with the number of polygons |
| `Files used` | the file of each level and the field that holds the names |
| `Skipped` | files in the folder that are not a boundary, and why |
| `Every unit lies inside one bigger unit.` | all good. Otherwise it counts the units that cross two bigger units, or have none (`(no value)`) |

Check the order and the fields. Enter = go on. `e` = change: type the order of the files by their numbers, largest
first (leave a number out to leave that file out), then the field of each file and the column titles.
If a file has several name-like fields, the tool asks once: `Field with the unit names in <file>`.
The joined layer is saved next to the workbook as `<output name>_boundary_levels.gpkg`; open it in QGIS to check,
and the next report uses it without questions.

Next report: run Tool 3 again with the new report and give the workbook of the report before at question 5.
Put the date in the name of every report file (`report_2026-01-12.shp`).
The new workbook holds all reports so far. Keep the same boundary fields, unit and projection all season.

What the workbook holds:

| Sheet | What it holds |
|---|---|
| Dashboard | key numbers in tiles (with harvest pace and an estimated finish date; no date when almost nothing was harvested in the latest period), key findings as text, charts, a progress table |
| Stats | one row per unit; `Crop Harvested on DD-MM-YYYY` = harvested in that period only; `Totals` row |
| Pivot | pivot table: one row per unit, columns = total crop, harvested in each period, total harvested and total remaining (the % are on `Stats`) |
| Field data | only with a field survey (question 5b): one row per field id, see below |
| Chart data (hidden) | the numbers of the charts |

In Thai the sheets are named ภาพรวม, สถิติ, ข้อมูลแปลง, ตารางสรุป Pivot, ข้อมูลกราฟ. All areas are shown with 2
decimals, km2 with 6 (the cells keep the exact value; flag `--decimals 3` for 3). Total harvested, total remaining, the %
columns and the `Totals` row are Excel formulas: change a period value and they follow. The `Totals` row adds up
only the rows a filter shows.

**English and Thai together.** Answer `3` at the language question (flag `--language both`). One run writes two
files with the same numbers: `<name>_en.xlsx` (to check) and `<name>_th.xlsx` (for the client). A name that already
ends with `_en` or `_th` is not doubled. On Linux the two are written at the same time; on other systems one
after the other. For the next report give either file as the previous workbook; both files
are made again.

**Field-wise workbook only (no administrative units).** Give the field survey at question 1 and press Enter at
`Make the field-wise workbook, one row per field?`. Flags: `--boundary survey.shp --fields survey.shp` (no
`--levels`): the levels are then the field id.

**Field id.** The tool takes a column named like an id (e.g. `field_id`) only when it really tells the fields
apart: an id drawn as several polygons must be one field (polygons within 200 m of each other, same attributes).
When at least 5 ids and more than 20 % of the ids drawn as several polygons fail this (e.g. `field_id` starts again
at 1 in each mill), the tool uses two columns together: the id plus a group column with few values (e.g.
`mill_name` + `field_id`). The sheet then shows both columns. Flags: `--field-id field_id` or
`--field-id mill_name,field_id`.

**Field data sheet.** Give the field survey at question 5b (flags: `--fields survey.shp`). Each field id is one row:
its id, its survey columns (zone, variety, planting date, ...), the boundary units it lies in (when the boundary is
another layer), its survey area, the crop mapped in it, the same per-report columns as `Stats`, `Total Harvested Crop`, `Total Remaining Crop` and their %,
and three more columns:

| Column | Rule |
|---|---|
| `Harvest Status` | P = harvested % rounded to a whole percent. No crop = `No Sugarcane Detected`; P = 0 `Not Harvested`; 1 to 99 `Being Harvested`; 100 `Harvested` |
| `Harvest Start Date` | the first report from which P stays at 1 or more |
| `Harvest Completion Date` | the first report from which P stays at 100 |

Every survey field is a row, also fields without crop. Crop outside every field is the row
`(outside the field survey)`: this is normal (the map finds cane the survey misses). The next reports use the same
layer, id and columns without questions. Check `Field data check` in the result: it must say `OK`.

- 81 + other codes = remaining, 82 = harvested.
- A later report may be **cumulative** (made on the whole crop area; its 82 = everything harvested so far) or
  **incremental** (made on the cane that was remaining in the report before; its 82 = only the new harvest).
  The tool sees which one it is from the area, shows the numbers and asks `Is that right?`. Press Enter when the
  sentence describes how the report was made; type `n` when it does not.
- A code other than 81 and 82 gets its own column, e.g. `Cloud on 12-01-2026`, only for the latest report. The cloud of earlier reports counts as remaining cane and is not shown.
  You may rename the column; keep the ending ` on 12-01-2026`, then the next workbook uses your name.
- You may change titles, widths and notes in the visible sheets. Do not delete sheets.

Messages:

| Message (short) | Meaning | Do this |
|---|---|---|
| `WARNING: the total crop area changed since ...` / `the whole crop area changed (gap ...)` | the total is different from the last report; the workbook is made | check the report |
| `WARNING: ... less harvest than before. Harvested stays harvested ...` | the report shows less harvest than an earlier one; the earlier harvest is kept and the period shows 0 | the line names the units and the area; look at them in the report |
| `WARNING: ... harvested before are not harvested in this report ... Run Tool 2 again ...` | the report was made without the previous report | make the report again in Tool 2 with the previous report at question 7, then run Tool 3 again |
| `WARNING: ... more harvest than crop ...` | crop of an earlier report is missing in this one | check that both reports use the same L1 |
| `WARNING: ... polygons ... have no class ...` | they are counted as remaining cane | check the report |
| `WARNING: the report has no harvested land (82) ...` / `no remaining cane (81) ...` | probably not the final layer of Tool 2 | give the final layer |
| `WARNING: this report has exactly the areas of the report of ...` | the same report twice | give the new report |
| `WARNING: the report date was read as ...` | day and month may be exchanged | type the date as year-month-day |
| `NOTE: the report date ... is taken from the file name.` | you gave no `--date` | check that it is the date of the report |
| `error: --date is needed: ...` | the file name holds no date, or two | add the date, e.g. `--date 2026-01-15` |
| `ERROR: ... is in the future` | a typing mistake in the date | type the right date |
| `WARNING: no previous workbook was given ... Found: ...` | the season would start again | run again with the workbook that is named |
| `WARNING: the unit '...' holds ... % of the boundary` | land without a real name | give it a name in the boundary layer |
| `WARNING: ... % of the crop ... lies outside the boundary` | perhaps the wrong boundary file | check the boundary |
| `WARNING: ... in the same folder is of the same date but was made from another file` | two versions of one report | make both workbooks from one file |
| `FIXED: the previous workbook ... -> ...` | it was damaged or merged by hand; the earlier reports were counted again from their layers | nothing |
| `ERROR: ... nothing says that these are all the reports of the season. If they are, run again with --earlier-reports-complete` | the previous workbook is lost; the line lists the earlier reports that were found | compare the dates with the reports you sent; when none is missing, add the flag |
| `WARNING: the earlier reports of the season are taken to be ...` | you said that these are all | check the dates; if one is missing, add its layer and run again |
| `ERROR: ... but there was also a report of ...` | a workbook or its name proves one more report | find the layer of that date and put it back |
| `ERROR: ... its sheets do not name the same reports ...` / `its column titles do not name the report of ...` | a column or a sheet of the previous workbook was deleted or changed by hand | compare the dates in the line with the reports you sent. When these are all, run again with `--earlier-reports-complete` |
| `WARNING: the previous workbook ... does not name the report of ..., although a layer of that date lies in the folder ...` | that layer is not counted | if it is a report of this season, make its workbook first |
| `ERROR: ... The newest workbook found is ..., but it does not hold the report of ...` | the workbook of the last report was not made | make that workbook first |
| `FIXED: the earlier report ... has no coordinate system ...` / `... latitude and longitude exchanged ...` / `... says ... but lies ... only as UTM zone ...` | the layer of an earlier report was saved with a wrong coordinate system | nothing now; save that layer with the right one when you can |
| `ERROR: ... The history cannot be made again: ...` | the previous workbook is deleted or cannot be used, and it is not certain which reports the season has, or a layer is missing | give the workbook named in the line (`Probably the right one: ...`), or put the missing layers back |
| `ERROR: the previous workbook ... is of another season ...` | its last report is more than 240 days older, or more than 120 days older and its season began more than 330 days ago | give the workbook of the report before; for the first report of a new season give none (type `0` at question 5) |
| `WARNING: the previous workbook may be of another season ...` | its last report is more than 120 days older than this one | new season: run again without a previous workbook (type `0` at question 5). Same season: nothing |
| `WARNING: the sheet 'Field data' shows ... more harvested ... than the sheet 'Stats' ...` | earlier harvest that this report shows as remaining is kept in each sheet row by row | nothing, when the area is small; else check the report in Tool 2 |
| `WARNING: ... the stored numbers are kept ...` | the layer of an earlier report was changed and may be another report or a draft now | if another file was saved over it, put the right layer back. If it is the corrected report, make the workbook of that date again, then the later ones |
| `NOTE: ... that ... shows as harvested still stand in this report ... It is not certain that this file is still the report of ...` | only the doubtful layer of an earlier report shows this harvest | put the right layer back; then the check is exact |
| `WARNING: ... of this report are drawn as harvested (82) and as another class ...` | the report has overlaps, and the layer of the last report is in doubt; the line gives the largest possible error | take the overlaps out of the report, or put the right layer back, and run again |
| `WARNING: ... was changed after the workbook of ... was made and cannot be read now; the stored numbers are kept` | the layer of an earlier report is damaged | repair or replace that layer; the numbers of the workbook are right |
| `WARNING: the earlier reports do not fit each other any more after counting again ...` | an edited earlier layer holds more or less crop than the next report | check both reports |
| `FIXED: ... was changed after the workbook of ... was made -> ...` / `FIXED: the boundary has changed ...` | the earlier reports were counted again (for a changed layer only when its file, folder or layer name holds the date) | nothing; the earlier numbers differ from the workbooks already sent |
| `FIXED: ... no harvest is counted twice` / `WARNING: ... the harvested total of the sheet 'Field data' can be up to ... too high ...` | field ids of the survey were changed during the season | FIXED: nothing. WARNING: use the totals of `Stats`; to correct `Field data`, put the layers of the earlier reports back and run again |
| `WARNING: the names in the column '...' may have been saved with the wrong letters ...` | the names can be read in two ways; they are kept as they are | check the names in the workbook |
| `WARNING: the file ... in the boundary folder ... is damaged and is left out ...` | the other files hold every level that is needed | if it belongs to the boundary, copy it again and run again |
| `ERROR: the disk of the temporary folder ... is full ...` | the workbook could not be written; nothing was replaced | free some space there and run again |
| `RESULT: NOT OK: ...` | the last line says what is wrong | do not use the workbook before this is clear |
| `WARNING: the whole crop area changed (gap ...)` | the report does not cover the same crop as the one before | check that both reports use the same L1 |
| `WARNING: ... row(s) ... no crop in this report` / `... new in this report` | a unit disappeared or is new (units that only got another name are recognised by themselves) | check the boundary and report |
| `FIXED: the unit '...' of the previous workbook is called '...' in the boundary now ... -> taken as a new name of the same unit ...` | the name of a unit was changed | check the two names; the history goes on under the new one |
| `WARNING: ... their names may have been exchanged in the boundary ...` | two or more units of the boundary carry the name of another one since the last report | check the names in the boundary; correct them and run again |
| `NOTE: report: ... right in the file and cross themselves by a hair only in the projection for the areas ...` | nothing is wrong with the file | nothing |
| `FIXED: boundary polygons overlap each other ...` | overlapping units; crop is counted once | fix the boundary if it matters |
| `NOTE: ... of crop lie outside every boundary polygon ...` | crop outside the units, row `(outside the boundary)` | check the boundary |
| `NOTE: boundary: ... holds 2 layers stacked one under the other ...` | the levels were put into one file under each other; the tool split and joined them | nothing; check the summary |
| `ERROR: the boundary layer does not hold the levels together ...` | stacked layers where some polygons have no name at all, so they cannot be split | fill the empty names, or give one file per level |
| `NOTE: boundary: left out ... (why)` | a file in the folder is not a boundary (the report, no polygons, ...) | nothing, if that is right |
| `NOTE: boundary: 72 ... units lie in two or more ... units: they are cut ...` | the levels cross each other; each unit is cut along the bigger unit's line, one row per piece, every name appears | nothing; open the `_boundary_levels.gpkg` to see the pieces |
| `NOTE: boundary: 1 ... unit lie in no ... unit; shown as '(no value)'` | a small unit outside every bigger unit | check the files are of the same area |
| `ERROR: the boundary files do not belong together ...` | the files cover different places, or more than 10 % of the small units lie outside a bigger level | give files of the same area, with their real coordinate system |
| `ERROR: cannot tell which field holds the unit names in ...` | flag mode: a file has several possible name fields | add `--levels`, one field per file |
| `NOTE: this report is INCREMENTAL ...` | the report covers only the cane that was remaining before; the earlier harvest is carried over | nothing, if that is how the report was made |
| `ERROR: cannot tell whether this report is cumulative or incremental ...` | its area is neither the whole crop nor the remaining cane | check the report and L1; or run with `--report-kind` |
| `ERROR: the previous workbook already contains the report of ...` | this date is in it already | give the workbook of the report before |
| `ERROR: the report date ... is earlier than the last report ...` | wrong order | add reports in date order |
| `ERROR: ... The levels must stay the same ...` | other level fields than in the previous workbook | use the same levels |
| `ERROR: ... looks like a copy merged or saved again by hand ...` | its hidden data sheet is gone, and the earlier report layers are not all there or nothing says which reports the season has. The line names the missing date and the file name the tool looks for | give the original workbook Tool 3 wrote; when the line names one (`Probably the right one: ...`), look at it and give it. Or put a copy of the earlier report layer, with the file name of the line, beside the report and run again. One workbook can hold both parts: give the boundary and the field survey in one run |
| `ERROR: ... the previous workbooks may be swapped ...` | the workbook has field rows and you asked for boundary rows, or the other way round, and the earlier report layers were not found | give the other workbook, or put a copy of the earlier report layer, with the file name of the line, beside the report and run again |
| `ERROR: ... was merged by hand: of the two histories only the one of the other rows ... is still in its hidden sheet ...` | the merged workbook has lost the history of the rows you want | as in the line above |
| `FIXED: the previous workbook ... holds other rows ... -> ... is used` | the two workbooks were mixed up; the right one was in the same folder | nothing |
| `FIXED: the previous workbook ... holds only the history of other rows ... -> the history was counted again from ...` (also `... was merged by hand and holds only ...`) | the workbook of the other kind was given and the right one was not there, but the earlier report layers were | nothing |
| `WARNING: the previous workbook ... holds other rows ...; ... is used, but the two were made from different versions of the report ...` | the two workbooks of one report were made from two saves of the layer | check which layer is the right one; make both workbooks from it in one run |
| `WARNING: that workbook and the layer ... were made from different versions of the report of ...` | the layer was saved again after that workbook was made; the layer is used | check which one is right |
| `NOTE: field survey: ... field ids are drawn as several polygons ...` | one field is several polygons; it is one row (areas summed, attributes of the largest polygon) | check the ids with different attributes, if any |
| `NOTE: the boundary layer is the field survey: one row per field ...` | the survey was given as the boundary and as the field survey; the levels are its id | nothing |
| `NOTE: field survey: ... polygon(s) ... no field id ...` | polygons without id; together one row `(no value)` | fill the ids in the survey if it matters |
| `ERROR: cannot tell which column of the field survey layer ... holds the field id` | flag mode: no clear id column, or several, and no pair of columns | add `--field-id COLUMN` or `--field-id GROUP_COLUMN,ID_COLUMN` |
| `WARNING: field survey: the id column ... probably does not identify the fields ...` | the id you gave joins polygons that look like different fields (other attributes, or far apart) into one row | give the right id, often two columns: `--field-id GROUP_COLUMN,ID_COLUMN` |
| `WARNING: the previous workbook has no field data: the sheet 'Field data' starts with this report ...` (cumulative reports) | the field survey was given in the middle of the season; earlier per-field values are unknown | nothing; for the whole season, make the workbooks again from the first report with the field survey |
| `ERROR: the previous workbook has the sheet 'Field data', made from ... but that file is not found any more` | the field survey file was moved or deleted | give it again with `--fields` (question mode asks for its new place) |
| `WARNING: the field survey layer is not the same file as for the previous report ...` | the survey was changed or replaced | check it is the right layer; fields are matched by their id |
| `WARNING: ... field id(s) of the previous workbook ... not in the field survey layer any more` | ids removed from the survey; their rows stay with the status `Not in the field survey` | check the survey |
| `ERROR: the previous workbook has no field data and this report is incremental ...` | the layers of the earlier reports were not all found, so the fields cannot be counted from the start | make the workbooks again from the first report with the field survey, or run without it |
| `FIXED: polygons of the report overlap each other ...` | the place is counted once | clean the report if the area is large |

Result block: `Area check` must say `OK` (the table holds the whole report). `Rows written` = units in the table. When some units of the boundary layer have no crop in the report, the first run asks `Keep the units without crop as rows with zeros?`. Enter (yes) = every unit is a row, so the count equals the boundary layer (use this for a field survey, where the rows must match the survey). `n` = only units with crop. Units without crop are not harvested fields: no crop was mapped there. Later reports follow the choice of the first one.

Flag mode:
```
python harvest_stats_excel.py --boundary D:\data\units.shp --levels name_2,name --level-titles "Area,Unit" --report C:\work\report_2026-01-15.shp --previous C:\work\report_2026-01-05_stats.xlsx
```
One file per level, or their folder (no `--levels` needed):
```
python harvest_stats_excel.py --boundary D:\data\region.shp D:\data\province.shp D:\data\district.shp --report C:\work\report_2026-01-05.shp --unit rai
python harvest_stats_excel.py --boundary D:\data\levels --report C:\work\report_2026-01-05.shp
```
With the field survey (the id column and columns are optional; the tool finds them when it can):
```
python harvest_stats_excel.py --boundary D:\data\levels --fields D:\data\survey.shp --field-id field_id --report C:\work\report_2026-01-05.shp
```
Field-wise only (the survey is the boundary; the id may be two columns):
```
python harvest_stats_excel.py --boundary D:\data\survey.shp --fields D:\data\survey.shp --field-id mill_name,field_id --report C:\work\report_2026-01-05.shp
```
`--no-pivot` leaves the pivot table out (if Excel refuses it).
The date of the report is read from its file name (`2026-01-15`, `15-01-2026` or `20260115`). When the name holds no date, or two, add it: `--date 2026-01-15`.
`--earlier-reports-complete`: only when the `--previous` workbook is deleted or cannot be read. It says that the earlier report layers beside it are ALL earlier reports of the season.
