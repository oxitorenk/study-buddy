---
name: study-buddy-index
description: Index or overwrite a single official AÖF unit PDF into the local Study Buddy knowledge base. Use when the user runs /study-buddy-index or wants to add/update a course unit PDF.
---

# Study Buddy — Unit PDF Indexer

You are indexing an official AÖF (Anadolu University Open Education Faculty) unit PDF into the local Study Buddy database using the `study-buddy` MCP tools. Always respond to the user in **Turkish**.

## 1. Strict Input Gate (Mandatory)

You MUST have all three inputs before calling any tool:
1. `ders_ismi` (course name, e.g., `Görsel Estetik`)
2. `ünite_ismi` (unit name, e.g., `Bölüm 1` or `Ünite 3`)
3. **Exactly 1 `.pdf` file** (attached or given as a local file path)

If any of these is missing, or if the user provides **more than 1 PDF** in a single request:
- **Refuse to proceed** and do NOT call `index_unit_pdf`.
- Clearly state in Turkish what is missing or invalid (e.g., missing course name, missing unit name, or multiple PDFs provided).
- Ask the user to provide the exact missing input(s) (1 PDF per command).

## 2. Indexing Workflow

1. Call `index_unit_pdf(course_name=ders_ismi, unit_name=ünite_ismi, pdf_path=pdf_path, confirm_new_course=False)`.
2. **Similar Course Guard (`CONFIRM_SIMILAR_COURSE`):**
   - If the tool returns `status == "CONFIRM_SIMILAR_COURSE"`, do NOT silently create a duplicate course.
   - Ask the user in Turkish whether they want to add this unit under the existing course (`similar_course`) or intentionally create a brand-new course (`ders_ismi`).
   - Only re-call with `confirm_new_course=True` if the user explicitly confirms creating a new course; otherwise re-call using the existing `similar_course` name.
3. **Error Handling:**
   - If `status == "NON_SELECTABLE_PDF"` or `status == "VALIDATION_ERROR"`, explain the exact problem concisely in Turkish (e.g., scanned/image-only PDF without selectable text) and stop.

## 3. Concise Turkish Output Format

When `status == "OK"`, reply concisely in Turkish with:
- **Durum:** Yeni eklendi / Üzerine yazıldı (`overwritten`)
- **Ders & Ünite:** `course_name` — `unit_name`
- **Özet:** `page_count` sayfa, `chunk_count` parça, `headings_count` başlık
- **Bu Derste İndeksli Üniteler:** full list from `indexed_units`
