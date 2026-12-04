"""
Document Studio (v5.8): the planning/vision engine, communicator (handoff) and frontend engine for every document
the tool produces -- PDF, Word, Markdown, HTML, Excel -- on top of the report model (app/report.py).

  planner   request + attachments + datasets -> vision (kind, audience, structure, brand asks, formats), the design
            questions (multiple choice, recommended option marked) and a plan (document spec with section briefs)
  spec      the feedback loop: patch operations over a planned document (sections, blocks, structure, theme, brand,
            outputs), versions kept so any change can be undone
  handoff   the communicator: validates the content against the data, the images and the theme, and states what each
            output format can and cannot show (capability matrix) before anything is rendered
  frontend  builds the formats through the renderers (Typst PDF, python-docx, HTML, Markdown, XlsxWriter) and
            checks the files that came out (pages, headings, pictures) so the answer can describe them honestly
"""
