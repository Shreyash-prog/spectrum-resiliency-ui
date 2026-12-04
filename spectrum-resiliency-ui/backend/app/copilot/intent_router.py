"""What kind of message is this? One router shared by the Data Analysis Agent engine and Spectrum's own agent.

  lineage   which column / table, where it is populated, what the mapping does
  lookup    a number, a list, a status
  why       cause of a change, root cause
  changed   what changed since the last look or version
  compare   two things side by side, reconcile
  report    the person asks for a document: build, rebuild, export, PDF, Excel
  followup  a short message that leans on the previous answer

Only `report` may produce a document. Every other kind is answered in chat at the grain asked, and the answer offers Export as PDF / Excel. The
router is plain rules, so it costs nothing, is predictable, and is unit-tested; an unclear message falls to `lookup` / `why`, never to `report`.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

INTENTS = ("lineage", "lookup", "why", "changed", "compare", "report", "standalone_report", "followup", "generate_pipeline", "convert_sql", "update_requirement", "jira_solution")
CODE_INTENTS = ("generate_pipeline", "convert_sql", "update_requirement", "jira_solution", "model_design", "domain_categorise")      # answered in chat; the files they deliver come from deliver_project / update_requirement_document

_DOC_NOUN = (r"(?:reports?|pdfs?|excel|xlsx?|spreadsheets?|workbooks?|documents?|docx|word (?:file|docs?|document)|ms word|decks?|slides?|slide deck|powerpoint|pptx?|presentations?|"
             r"briefs?|one-pager|summary document|write-?up|html(?: (?:page|file|report|document))?|csv|docs?)")
_DOC_VERB = r"(?:build|create|generate|make|produce|prepare|draft|write|rebuild|regenerate|re-?run|export|download|give(?: me)?|send(?: me)?|provide|share|get me|grab|save|hand me|let me have|print|dump)"
# "... and give a document which I can download", "a downloadable file": the person asks for a file, whatever the first half of the message asks
# "Expected Deliverable: A detailed HTML report ...", "I need an HTML report", "provide a PDF document": a specified deliverable is a request for the file, wherever it sits in a long brief
_DELIVERABLE = re.compile(r"\b(?:expected deliverables?|deliverables?)\b[^.?!]{0,120}\b(?:report|document|workbook|spreadsheet|deck|presentation|pdf|excel|xlsx|docx|pptx)\b|"
                          r"\b(?:html|pdf|excel|word|powerpoint) (?:report|document|file)\b|"
                          r"\b(?:i )?(?:want|need|give me|send me|get me|provide|prepare|produce|share)\b[^.?!]{0,40}\b(?:html|pdf|excel|xlsx|docx|pptx|powerpoint)\b|"
                          rf"\bi(?:'d| would)? (?:like|want|need)\b[^.?!]{{0,30}}\b{_DOC_NOUN}\b|\b(?:i )?(?:want|need)\b[^.?!]{{0,30}}\b{_DOC_NOUN}\b", re.I)
_DOWNLOAD = re.compile(r"\b(?:downloadable|(?:which|that) (?:i|we) can download)\b", re.I)
_REPORT = re.compile(rf"\b{_DOC_VERB}\b[^.?!]{{0,60}}\b{_DOC_NOUN}\b|\b{_DOC_NOUN}\b[^.?!]{{0,30}}\b(?:please|for me|of this|of the above|of that)\b|\bas an? (?:pdf|excel|report|document|workbook)\b|\bexport (?:this|that|the above|it)\b", re.I)
# "the document for X, no need to relate it with Y", "only the X part", "without the Y section", "a separate report for X": a NEW document made from part of the earlier analysis
_SUBSET = re.compile(r"\bno need to (?:relate|link|connect|mix|tie|include|mention)\b|\b(?:do not|don'?t|without|exclude|leave out|drop|skip)\b[^.?!]{0,40}\b(?:relat\w*|link\w*|mention\w*|includ\w*)?[^.?!]{0,25}\b(?:section|part|issue|topic|analysis)\b|"
                     r"\b(?:only|just)\b[^.?!]{0,30}\b(?:the )?[\w/ -]{0,30}\b(?:part|section|issue|topic)\b|\bseparate(?:ly)? (?:document|report|pdf|file)\b|\bstand-?alone (?:document|report|pdf)\b|"
                     r"\b(?:document|report|pdf) (?:for|about|on) (?:the )?[\w/ -]{1,40}\b(?:issue|failure|error|part|section)\b", re.I)
_LINEAGE = re.compile(r"\b(lineage|which (?:column|table|job|mapping)|what (?:column|table) (?:is|are|gets)|where (?:is|was|does|do|did) .{0,40}(?:populated|loaded|derived|come from|coming from|updated|written|first)|(?:updated|populated|loaded|derived|sourced) (?:from|by)|source of|comes? from|mapping (?:document|sheet|rule)|first populated|data flow|upstream of|downstream of|which sql|"
                      r"end[- ]to[- ]end\b[^.?!]{0,60}\b[a-z][a-z0-9]*_[a-z0-9_$#]+|\b[a-z][a-z0-9]*_[a-z0-9_$#]+\b[^.?!]{0,40}\bend[- ]to[- ]end|upstreams?|downstreams?|what (?:loads|feeds|populates|reads|writes|uses|consumes)|who (?:loads|feeds|populates|reads|writes|uses|consumes)|"
                      r"what (?:breaks|is affected|gets affected|would break|will break)|impact analysis|which (?:workflows?|sessions?|mappings?))\b", re.I)
_WHY = re.compile(r"\b(why|root cause|what caused|cause of|reason for|what happened|how come|explain (?:why|the (?:drop|spike|difference|issue)))\b", re.I)
_CHANGED = re.compile(r"\b(what (?:has )?changed|changed since|since (?:the )?(?:last|previous)|difference since|what.?s new|any change|diff(?:erence)? (?:from|vs|against) (?:the )?(?:last|previous))\b", re.I)
_COMPARE = re.compile(r"\b(compare|comparison|versus|vs\.?|reconcile|reconciliation|difference between|side by side|against (?:the )?(?:backup|baseline|last))\b", re.I)
_LOOKUP = re.compile(r"\b(how many|how much|count|total|what is|what are|what was|show me|list|top \d+|which \w+ (?:are|is|have|has)|status of|is there|are there)\b", re.I)
_DIALECT = r"(?:oracle|pl/?sql|bigquery|big query|snowflake|databricks|spark(?: sql)?|pyspark|redshift|postgres(?:ql)?|mysql|t-?sql|sql server|athena|trino|presto|teradata|hive|informatica|dbt|glue|gcp|aws)"
_CONVERT = re.compile(rf"\b(?:convert|translate|migrate|port|transpile|rewrite|move)\b[^.?!]{{0,80}}\b(?:sql|quer(?:y|ies)|procedure|stored proc\w*|code|script|view|mapping|logic)\b[^.?!]{{0,60}}\b(?:to|into|for|in)\b[^.?!]{{0,12}}{_DIALECT}|\b{_DIALECT}\s*(?:to|->|→|into)\s*{_DIALECT}\b", re.I)
_REQ_NOUN = r"(?:requirements?|spec(?:ification)?|brd|frs|s2t|s2tm|mapping(?: sheet| document| workbook| spec)?|source[- ]to[- ]target|design doc(?:ument)?|document|doc|workbook|word file|excel)"
_REQ_EXPLICIT = r"(?:requirements?|spec(?:ification)?|brd|frs|s2tm?|mapping (?:sheet|document|workbook|spec)|source[- ]to[- ]target|design doc(?:ument)?)"
_EDIT_VERB = r"(?:update|change|edit|revise|modify|amend|correct|fix|replace|add|remove|delete|rename)"
_QUESTION_START = re.compile(r"^\s*(?:why|what|when|where|who|whom|which|how|did|was|were|is|are|does|do|has|have|had|can you tell|could you tell)\b", re.I)
# an imperative: the edit verb opens the sentence (optionally after please / can you / I want you to ...), so "why was the spec updated yesterday?" is not one
_IMPERATIVE = re.compile(rf"(?:^|[.!?:;]\s+)(?:(?:please|kindly)\s+)?(?:(?:can|could|would|will) you\s+(?:please\s+)?|i (?:want|need|would like) you to\s+|i(?:'d| would) like (?:you )?to\s+|let'?s\s+|go ahead and\s+)?{_EDIT_VERB}\b", re.I)
_UPDATE_REQ = re.compile(rf"\b{_EDIT_VERB}\b[^.?!]{{0,80}}\b{_REQ_NOUN}\b", re.I)
_CODE_NOUN = r"(?:sql|logic|code|mapping|models?|pipelines?|dags?|jobs?|etl|elt|transformations?|notebooks?|scripts?|workflow|merge|procedure|dataflow|project)"
_CODE_VERB = r"(?:generate|write|create|build|develop|produce|implement|code|draft|give me|prepare|design(?!\s+(?:of|for|decisions?|choices?|docs?|documents?|review|patterns?)\b))"
_WRITE_SQL = re.compile(rf"\b{_CODE_VERB}\b[^.?!]{{0,40}}\b(?:sql|quer(?:y|ies)|logic|rule|check|statement|code|script)\b", re.I)
_ETL_WORDS = re.compile(rf"\b(?:etl|elt|pipeline|dag|dbt|informatica|powercenter|iics|databricks|delta (?:lake|table|merge)|bigquery|dataform|gcp dataflow|dataflow job|cloud composer|aws glue|glue job|redshift|athena|snowflake|step functions|mwaa|airflow|pyspark|spark (?:sql|job))\b|\b(?:from|per|based on|using)\b[^.?!]{{0,30}}\b(?:the )?(?:requirement|spec|mapping|document|brd|jira|ticket|story)\b", re.I)
_MODEL_NOUN = re.compile(r"\b(?:data model(?:l?ing)?|logical model|conceptual model|physical model|erd|er diagram|entity[- ]relationship|star schema|snowflake schema|data vault|dimensional model|subject areas?|data dictionary|domain model)\b", re.I)
_MODEL_VERB = re.compile(r"\b(?:design|create|build|draft|propose|generate|model|export|produce|prepare|sketch|reverse[- ]engineer|give me|need)\b", re.I)
_CATEGORISE = re.compile(r"\b(?:categori[sz]e|classif(?:y|ication)|tag|label)\b[^.?!]{0,60}\b(?:tables?|columns?|schema|catalog|sensitiv\w*|pii|domains?|subject areas?)\b", re.I)
_CATEGORISE_ASK = re.compile(r"\b(?:which|what) (?:columns?|fields?) (?:are|hold|contain|carry) (?:sensitive|pii|personal)\b|\bpii columns?\b|\bdata classification\b|\bsensitivity (?:tagging|classes|class)\b", re.I)
_JIRA_KEY = re.compile(r"\b[A-Z][A-Z0-9_]{1,15}-\d{1,7}\b")
_SOLUTION = re.compile(r"\b(?:solution|recommend\w*|approach|design|implement\w*|how (?:should|do|can|would) (?:we|i)|deep[- ]?dive|understand|options|trade-?offs?|propose|build this|fulfil\w*|solve)\b", re.I)
_REFERS = re.compile(r"\b(it|that|those|them|these|this|same|also|and for|what about|how about|then|so)\b", re.I)

# ---- is the person asking for a FILE? (a request, not a mention, not a negation, not a question about files)
# A match of a request pattern only counts when its own sentence passes four guards: it is not negated ("please do not send me a pdf", "no excel please"),
# the file word is not the start of a longer noun phrase ("the excel logic", "the document count", "the pdf generation job status"), the sentence is not a
# question about files ("what is an html report?", "why is the excel download slow") unless a coordinated request follows ("... and give me a document"),
# and it is not a statement about what the person can do themselves ("I can download it myself").
_CAN_I_GET = re.compile(rf"\b(?:can|could|may|would|will) (?:i|you|we)(?: please)?(?: just)? (?:get|have|see|download|receive|grab|pull|obtain|send|give|make|build|create|generate|export|produce|prepare|share)\b[^.?!]{{0,40}}?\b{_DOC_NOUN}\b", re.I)
_TURN_INTO = re.compile(rf"\b(?:turn|convert|put|save|export|make|format)\s+(?:this|it|that|the above|these|them|all of this)\b[^.?!]{{0,30}}\b(?:into|to|as|in)\s+(?:a |an |the )?{_DOC_NOUN}\b", re.I)
_UPDATE_DOC = re.compile(r"\b(?:update|refresh|redo|re-?do|revise|re-?run)\s+(?:the|this|that|my|our)\s+(?:report|pdf|excel|workbook|document|deck|spreadsheet|presentation)\b", re.I)
_BARE_FORMAT = re.compile(r"^\s*(?:as |in |to |into |give me |send me )?(?:a |an |the )?(?:pdf|excel|xlsx|html|docx|word|csv|pptx|powerpoint|slides?)(?: (?:please|pls|thanks|version|file|doc|format))?\s*[.!]?\s*$", re.I)
_FOREIGN = re.compile(
    r"\b(?:dame|d[áa]me|env[ií]ame|m[áa]ndame|hazme|gen[eé]ra(?:me)?|exporta|necesito|quiero|prepara|schick(?:e)? mir|sende mir|gib mir|ich (?:brauche|m[öo]chte|will)|exportiere|erstelle|erzeuge|"
    r"envoie(?:z)?-?moi|donne(?:z)?-?moi|g[ée]n[èe]re|exporte|j'ai besoin|je veux|je voudrais)\b[^.?!]{0,40}?\b(?:informe|reporte|archivo|documento|hoja de c[áa]lculo|excel|pdf|bericht|datei|dokument|"
    r"rapport|fichier|tableur|pr[ée]sentation|diapositivas|folien|word|csv|html)\b|"
    r"\b(?:pdf|excel|word|csv|html|informe|reporte|bericht|rapport)\s+(?:bitte|por favor|s'il (?:vous|te) pla[iî]t)\b", re.I)
_FILE_REQ = (_REPORT, _DELIVERABLE, _DOWNLOAD, _CAN_I_GET, _TURN_INTO, _FOREIGN)
_NEG_CLAUSE = re.compile(r"(?:\b(?:don'?t|do not|dont|doesn'?t|never|without|no|not|nor|skip|avoid|instead of|rather than|stop|nothing|can'?t|cannot|can not|unable to|won'?t|"
                         r"nicht|kein(?:e|en)?|ohne|sin|pas de|sans|nunca|jamais)\b|\bno need (?:for|to)\b|\bne\b[^.?!]{0,20}\bpas\b)(?:\W+\w+){0,4}\W*$", re.I)
_CLAUSE_BREAK = re.compile(r"[,;:]|\s[-–—]\s|\b(?:but|and|then|so|however|although|though|because|if|when)\b", re.I)
_MENTION_AFTER = re.compile(r"^[\s-]*(?:(?:and|or) \w+ )?(?:logic|status|statuses|jobs?|feeds?|tables?|counts?|columns?|names?|schemas?|process(?:es)?|generation|generators?|export jobs?|conversion|"
                            r"converters?|libraries|library|tools?|paths?|locations?|folders?|buckets?|s3|transfers?|extract jobs?|etl|mappings?|rules?|validation|issues?|errors?|failures?|file transfers?|"
                            r"templates?|parsers?|readers?|loaders?|load|tabelle)\b", re.I)
_ASKING_START = re.compile(r"^\s*(?:(?:and|so|also|but|ok|okay)[ ,]+)?(?:why|what|when|where|who|whom|which|how|did|was|were|is|are|does|do|has|have|had|explain|describe|tell me|help me (?:understand|with)|"
                           r"walk me through|show me how|i (?:want|would like|need) to (?:understand|know|see why|learn|check)|clarify|can you (?:tell|explain)|could you (?:tell|explain))\b", re.I)
_COORDINATED = re.compile(r"\b(?:and|then|also|plus|&)\s+(?:please\s+)?(?:also\s+)?(?:give|send|provide|export|create|generate|make|build|produce|prepare|download|share|attach)\b", re.I)
_OWN_ACTION = re.compile(r"^\s*(?:(?:and|so|but|then|also)\s+)?(?:i|we)(?:'ll|'m|'ve| will| shall| can| could| may| am going to| are going to| already| just| also| still| have| had)*\s*$", re.I)
# "generate a report of ETL failures yesterday": the thing to produce is a document ABOUT ETL, not ETL code ("write a report generation job in Glue" is code)
_REPORT_OBJECT = re.compile(r"\b(?:generate|create|build|make|produce|prepare|draft|write)\s+(?:me\s+)?(?:an?|the)\s+(?:[\w-]+\s+){0,2}(?:report|pdf|document|workbook|deck|presentation|spreadsheet)\b(?!\s+(?:generation|generator|job|pipeline|dag|script|code|model|loader))", re.I)
# An earlier document exists in the conversation and the message works ON it ("add a section on lineage", "change the chart", "make it shorter", "put it in the report", "also add the queries").
_EDIT_VERBS = (r"(?:add|include|insert|append|remove|delete|drop|rename|retitle|change|update|fix|edit|revise|rewrite|shorten|lengthen|expand|extend|reorder|move|replace|put|make|tweak|adjust|correct|restyle|"
               r"simplify|trim|cut|redo|rebuild|regenerate|refresh|attach|embed|merge|split|translate|highlight|resize)")
_DOC_PART = (r"(?:sections?|chapters?|paragraphs?|pages?|titles?|headings?|charts?|graphs?|diagrams?|tables?|appendix|appendices|summary|conclusions?|recommendations?|lineage|queries|query appendix|sql|"
             r"query list|list of queries|queries list|captions?|legends?|colou?rs?|theme|fonts?|logo|cover|toc|table of contents|executive summary|findings?|q-?ids?|citations?|references?|marts?|root cause|impact|remediation|timeline|kpis?|trend|text|wording|tone|length|steps|actions|"
             r"report|document|pdf|html|workbook|excel|deck|slides?)")
_EDIT_DOC = re.compile(
    rf"^\s*(?:(?:please|pls|kindly|also|and|now|then|ok|okay|next|can you|could you|would you|will you|i(?:'d| would) like you to|i want you to|let'?s)[ ,]+)*{_EDIT_VERBS}\b[^.?!]{{0,60}}?(?:\b{_DOC_PART}\b|\b(?:it|this|that|there)\s*$|\b(?:in|into|to|on) (?:it|the report|the document|the pdf|the file)\b)|"
    rf"^\s*(?:(?:please|also|and|now|then)[ ,]+)*(?:make|keep) it (?:shorter|longer|simpler|cleaner|clearer|bigger|smaller|more \w+|less \w+|brief|detailed)\b|"
    r"^\s*(?:(?:please|also|and|now|then)[ ,]+)*(?:rebuild|regenerate|redo|re-?run|refresh)(?: it| the \w+)?\s*[.!]?\s*$|"
    r"\b(?:a[ñn]ade|agrega|incluye|quita|elimina|cambia|actualiza|f[üu]ge|entferne|[äa]ndere|aktualisiere|ajoute|supprime|modifie)\b[^.?!]{0,40}\b(?:secci[óo]n|gr[áa]fico|tabla|informe|reporte|abschnitt|diagramm|tabelle|bericht|section|graphique|tableau|rapport)\b", re.I)
_DATA_WORDS = re.compile(r"\b(?:where|filter|join|clause|rerun|re-run|run the|columns?|predicates?|group by|order by|limit|duplicates?|partition|hint|index)\b", re.I)
_SENT = re.compile(r"(?<=[.?!])\s+|\n+")
_FOLD = 6000                                                           # a longer message is judged on its first and last 3000 characters (the request is in the brief's head or its tail)


def _fold(text: str) -> str:
    return text if len(text) <= _FOLD else text[:_FOLD // 2] + "\n" + text[-_FOLD // 2:]


def _edits_the_document(low: str) -> bool:
    """Only called when a document exists in the conversation: an instruction (not a question, not a negation) that works on it."""
    low = _fold(low)
    for sentence in (x for x in _SENT.split(low) if x.strip()):
        if _ASKING_START.match(sentence) and not _COORDINATED.search(sentence):
            continue
        m = _EDIT_DOC.search(sentence)
        if m and _DATA_WORDS.search(sentence):                         # "add a filter for site 132 and rerun the query": a change to the QUERY, not to the document
            continue
        if m and not _NEG_CLAUSE.search(_CLAUSE_BREAK.split(sentence[:m.start()])[-1]) and not _OWN_ACTION.match(sentence[:m.start()]):
            return True
    return False


def _bare_noun_asked(low: str) -> bool:
    """A file word in a message that is not a question ('only the athena part as a separate pdf'), with no negation before it and no longer noun phrase after it."""
    if _QUESTION_START.match(low):
        return False
    for m in re.finditer(rf"\b{_DOC_NOUN}\b", _fold(low)):
        before = _CLAUSE_BREAK.split(low[max(0, m.start() - 60):m.start()])[-1]
        if _NEG_CLAUSE.search(before) or _OWN_ACTION.match(before) or _MENTION_AFTER.match(low[m.end():m.end() + 40]):
            continue
        return True
    return False


def _asks_for_file(low: str, has_history: bool = False, has_report: bool = False) -> bool:
    """True when the message asks for a document, in any phrasing, in any language we know a little of, and the matching sentence is not a negation, a mention or a question about files."""
    import bisect
    low = _fold(low)
    if _BARE_FORMAT.match(low):
        return True
    bounds = [0] + [m.end() for m in _SENT.finditer(low)] + [len(low) + 1]
    pats = list(_FILE_REQ) + ([_UPDATE_DOC] if (has_history or has_report) else [])
    for rx in pats:
        for m in rx.finditer(low):
            st, en = m.span()
            k = bisect.bisect_right(bounds, st) - 1
            sent_start = bounds[k]
            sent_end = bounds[k + 1] if k + 1 < len(bounds) else len(low)
            sentence = low[sent_start:sent_end]
            clause = _CLAUSE_BREAK.split(low[sent_start:st])[-1]
            if _NEG_CLAUSE.search(clause) or _OWN_ACTION.match(clause):
                continue
            strong = rx is _DELIVERABLE and re.match(r"\s*(?:expected )?deliverables?\b", m.group(0), re.I) is not None
            if not strong and _MENTION_AFTER.match(low[en:en + 40]):
                continue
            if not strong and _ASKING_START.match(sentence) and not _COORDINATED.search(sentence):
                continue
            return True
    return False



# ---- a request that NAMES its output file, or is written as a deliverable brief
# Real run (35 minutes): "... WORKBOOK Billing_GP_Third_Pass.xlsx - Summary: one row per check ... One sheet per section ... Charts: ..." was read as a
# question ('why'), so create_file was withheld and no workbook was delivered. A brief like that has no "build me" verb: it names the file, or describes it
# under a heading. Both are requests for the file. A file that is only READ ("the attached X.xlsx", "in X.xlsx", "why did Billing.xlsx load fail") is not.
_OUT_EXT = r"(?:xlsx|xlsm|csv|docx|pdf|pptx|html|md)"
_OUT_FILE = re.compile(rf"(?<![\w/\\@:.-])([A-Za-z0-9][\w.()-]*\.({_OUT_EXT}))(?![\w/-])", re.I)
_INPUT_CUE = re.compile(r"\b(?:attached|attachment|uploaded|upload|existing|earlier|previous|old|original|source|input|from|in|inside|within|of|read|reading|reads|open|opened|load|loaded|loading|parse|parsed|"
                        r"using|use|per|see|check|review|compare(?:d)? (?:with|to|against)|against|versus|vs\.?|like|based on|according to|did|does|is|was|about)\s+(?:(?:the|my|our|this|that|your|file|workbook|document|report)\s+){0,3}[\"'`(]*$", re.I)
_OUTPUT_CUE = re.compile(r"\b(?:workbook|deliverables?|output|outputs|result file|file name|filename|named|called|titled|name it|call it|save (?:it )?(?:as|to)|as|into|to a file|write|build|create|generate|produce|"
                         r"export|deliver|return|give me|send me|provide|make|prepare|report)\b[^.?!\n]{0,40}$|[:=→>-]\s*[\"'`(]*$", re.I)
_HEADING = re.compile(r"(?m)^[\s>*#\-\d.)]*(?:WORKBOOK|WORKBOOKS|DELIVERABLE|DELIVERABLES|SPREADSHEET|EXCEL FILE|OUTPUT FILE)\b|^[\s>*#\-\d.)]*(?:REPORT|OUTPUT|OUTPUTS|FILE|FILES|DECK|DOCUMENT)\s*:")
_FILE_SHAPE = re.compile(r"\bone (?:sheet|tab|worksheet) per\b|\b(?:a |an |the )?(?:summary|charts?|samples?|sql|queries|data|details?) (?:sheet|tab)\b(?!\s+(?:is|was|has|had|shows?|says?|contains?|lists?)\b)|"
                         r"\bnative excel charts?\b|\bwith real charts(?: and formulas)?\b|\breal (?:excel )?formulas\b", re.I)
_FILE_NOUN = re.compile(r"\b(?:work ?books?|spreadsheets?)\b", re.I)
_NOUN_INPUT = re.compile(r"\b(?:attached|attachment|uploaded|existing|earlier|previous|old|original|source|input|from|in|inside|within|of|read|reading|open|load|loaded|parse|using|use|per|see|check|review|"
                         r"compare(?:d)? (?:with|to|against)|against|versus|like|based on|according to|is|was|about)\s+(?:(?:the|my|our|this|that|your|a|an)\s+){0,2}(?:excel\s+)?$", re.I)
_FMT_OF_NOUN = (("xlsx", re.compile(r"\b(?:work ?books?|spreadsheets?|excel|xlsx|sheet per|charts? sheet|summary sheet)\b", re.I)), ("pptx", re.compile(r"\b(?:deck|slides?|powerpoint|pptx)\b", re.I)),
                ("docx", re.compile(r"\b(?:word (?:file|document)|docx)\b", re.I)), ("pdf", re.compile(r"\bpdf\b", re.I)), ("html", re.compile(r"\bhtml\b", re.I)), ("csv", re.compile(r"\bcsv\b", re.I)))


def _sentence_at(text: str, pos: int) -> str:
    """The sentence (or line) of `text` that holds position `pos`."""
    start = text.rfind("\n", 0, pos) + 1
    ends = [start + m.end() for m in re.finditer(r"[.?!]\s", text[start:pos])]
    start = ends[-1] if ends else start
    nl = text.find("\n", pos)
    m2 = re.search(r"[.?!](?:\s|$)", text[pos:])
    cands = [x for x in (nl, (pos + m2.start() + 1) if m2 else -1) if x != -1]
    return text[start:min(cands) if cands else len(text)]


def _is_question(sentence: str) -> bool:
    s = sentence.strip()
    return bool((_ASKING_START.match(s) or s.endswith("?")) and not _COORDINATED.search(s))


def named_deliverable(question: str) -> Optional[Dict[str, str]]:
    """{file_name?, format, how} when the message names the file it wants or is written as a deliverable brief; None for a plain question, a negation, or a
    file that is only read. Looks at the WHOLE message (a long brief names its file in the middle). Pure: tests call it."""
    q = question or ""
    if not q.strip():
        return None
    for m in _OUT_FILE.finditer(q):
        name, ext = m.group(1), m.group(2).lower()
        line_start = q.rfind("\n", 0, m.start()) + 1
        before = q[line_start:m.start()]
        if re.search(r"https?://\S*$|\S+[/\\]$", before):
            continue
        sentence = _sentence_at(q, m.start())
        clause = _CLAUSE_BREAK.split(before)[-1] if before.strip() else ""
        if _INPUT_CUE.search(before[-70:]) or _NEG_CLAUSE.search(clause) or _is_question(sentence):
            continue
        if _MENTION_AFTER.match(q[m.end():m.end() + 40].lower()):
            continue
        starts_line = not re.sub(r"[\s>*#\-\d.)\"'`(]", "", before)
        if starts_line or _OUTPUT_CUE.search(before[-90:]):
            return {"file_name": name, "format": "xlsx" if ext == "xlsm" else ext, "how": "names the output file"}
    fmt = next((f for f, rx in _FMT_OF_NOUN if rx.search(q)), "xlsx")
    hm = _HEADING.search(q)
    if hm:
        doc_head = bool(re.search(r"REPORT|DOCUMENT", hm.group(0)))
        return {"format": next((f for f, rx in _FMT_OF_NOUN if rx.search(q)), "pdf" if doc_head else "xlsx"), "how": "has a deliverable heading"}
    for m in _FILE_SHAPE.finditer(q):
        sentence = _sentence_at(q, m.start())
        before = q[q.rfind("\n", 0, m.start()) + 1:m.start()]
        if _is_question(sentence) or _NEG_CLAUSE.search(_CLAUSE_BREAK.split(before)[-1]) or _NOUN_INPUT.search(before[-60:]):
            continue
        return {"format": "xlsx", "how": "describes the file's sheets or charts"}
    for m in _FILE_NOUN.finditer(q):
        sentence = _sentence_at(q, m.start())
        before = q[q.rfind("\n", 0, m.start()) + 1:m.start()]
        if _is_question(sentence) or _NEG_CLAUSE.search(_CLAUSE_BREAK.split(before)[-1]) or _NOUN_INPUT.search(before[-60:]) or _OWN_ACTION.match(_CLAUSE_BREAK.split(before)[-1]):
            continue
        if _MENTION_AFTER.match(q[m.end():m.end() + 40].lower()) or re.match(r"\s+(?:is|was|has|had|shows?|says?|contains?|lists?|does|did|looks?)\b", q[m.end():m.end() + 20], re.I):
            continue
        return {"format": "xlsx", "how": "asks for a workbook"}
    return None


_COULD_NOT_BUILD = re.compile(r"\b(?:file|workbook|spreadsheet|excel|report|document|pdf|deck)\b[^.\n]{0,60}\b(?:tool|tools)\b[^.\n]{0,40}\b(?:not available|unavailable|withheld|not open|missing|is not offered)\b|"
                              r"\b(?:tool|tools)\b[^.\n]{0,40}\b(?:not available|unavailable|withheld)\b[^.\n]{0,60}\b(?:file|workbook|spreadsheet|excel|report|document|pdf)\b|"
                              r"\b(?:could not|couldn't|cannot|can't|can not|unable to|not able to|did not|didn't)\b[^.\n]{0,30}\b(?:build|create|write|produce|generate|deliver|save|export)\b[^.\n]{0,50}\b(?:file|workbook|spreadsheet|excel|xlsx|report|document|pdf|deck)\b|"
                              r"\bno (?:file|workbook|spreadsheet|report|document) (?:was|could be|can be) (?:built|created|written|produced|delivered)\b|\bNo such tool available\b", re.I)
_KIND_WORDS = {"why": "a question about a cause", "lookup": "a question for a figure or a list", "lineage": "a lineage question", "changed": "a question about what changed", "compare": "a comparison",
               "followup": "a short follow-up"}


def withheld_file_notice(route: Optional[Dict[str, Any]], engine: str, answer: str) -> Optional[Dict[str, Any]]:
    """The notice for an answer that says it could not build a file WHILE the file tools were withheld for the message: the reason, and what to type. None
    when a file tool was open (then the answer's own words are the explanation) or the answer says no such thing."""
    if not route or not _COULD_NOT_BUILD.search(answer or ""):
        return None
    denied = set(denied_tools(route, engine))
    makers = FILE_MAKERS_DAA if engine == "daa" else FILE_MAKERS_SPECTRUM
    if not all(t in denied for t in makers if t not in ("deliver_project", "update_requirement_document", "export_model")):
        return None
    kind = _KIND_WORDS.get(str(route.get("intent") or ""), "a chat question")
    return {"type": "notice", "level": "warn", "code": "file_tools_withheld",
            "text": f"No file was built. This message was read as {kind}, not as a request for a file, so the file tools were withheld for it. "
                    "Ask for the file in so many words (for example \"Build the workbook Results.xlsx from this analysis\") and it is built from what was found here."}


def _wants_requirement_edit(q: str, low: str, has_attachment: bool) -> bool:
    """An instruction (not a question) to change a requirement document. With a document attached any document noun will do; without one the message has to
    name a requirement-like document explicitly. 'Why was the spec updated yesterday?' is a question about history, not an edit."""
    if _QUESTION_START.match(low) or low.rstrip().endswith("?") and not _IMPERATIVE.search(low):
        return False
    if not _IMPERATIVE.search(low) or not _UPDATE_REQ.search(low):
        return False
    if has_attachment:
        return True
    return bool(re.search(rf"\b(?:attached|this|the|my|our)\s+{_REQ_EXPLICIT}\b", low))


def _classify(question: str, *, has_history: bool = False, has_report: bool = False, has_attachment: bool = False) -> Dict[str, Any]:
    """The kind of message, whether it may produce a document, and a short reason for the log (never shown to the person)."""
    q = _fold((question or "").strip())
    low = q.lower()
    words = len(low.split())
    asks_file = _asks_for_file(low, has_history, has_report)
    deliverable = named_deliverable(question or "")               # the WHOLE message: a brief names its output file anywhere ("WORKBOOK Billing_GP_Third_Pass.xlsx - Summary: ...")
    if deliverable:
        asks_file = True
    if _wants_requirement_edit(q, low, has_attachment):
        return {"intent": "update_requirement", "build_document": False, "reason": "asks to change a requirement document"}
    if _CONVERT.search(low):
        return {"intent": "convert_sql", "build_document": False, "reason": "asks to convert SQL to another platform"}
    if _CATEGORISE_ASK.search(low) or (_CATEGORISE.search(low) and not _QUESTION_START.match(low)):
        return {"intent": "domain_categorise", "build_document": False, "reason": "asks to categorise tables or columns by domain or sensitivity"}
    if _MODEL_NOUN.search(low) and _MODEL_VERB.search(low) and not _QUESTION_START.match(low):
        return {"intent": "model_design", "build_document": False, "reason": "asks for a data model or its documents"}
    if _JIRA_KEY.search(q) and _SOLUTION.search(low):
        return {"intent": "jira_solution", "build_document": False, "reason": "asks for a solution to a Jira issue"}
    if re.search(rf"\b{_CODE_VERB}\b[^.?!]{{0,60}}\b{_CODE_NOUN}\b", low) and _ETL_WORDS.search(low) and not (asks_file and _REPORT_OBJECT.search(low)):
        return {"intent": "generate_pipeline", "build_document": False, "reason": "asks for pipeline code from a requirement"}
    if (asks_file or _bare_noun_asked(low)) and has_history and _SUBSET.search(low):
        return {"intent": "standalone_report", "build_document": True, "reason": "asks for a new document from part of the earlier analysis"}
    if asks_file or (has_report and _edits_the_document(low)) or (has_report and re.search(r"\b(rebuild|regenerate|update the report|add (?:this|that|it) to the report|new version)\b", low) and not _NEG_CLAUSE.search(_CLAUSE_BREAK.split(low.split("rebuild")[0].split("regenerate")[0])[-1])):
        return {"intent": "report", "build_document": True, "reason": "asks for a document" + (f" ({deliverable['how']})" if deliverable else ""),
                **({"file_format": deliverable["format"], **({"file_name": deliverable["file_name"]} if deliverable.get("file_name") else {})} if deliverable else {})}
    if _LINEAGE.search(low):
        return {"intent": "lineage", "build_document": False, "reason": "asks where a column or table comes from"}
    if _CHANGED.search(low):
        return {"intent": "changed", "build_document": False, "reason": "asks what changed"}
    if _WHY.search(low):
        return {"intent": "why", "build_document": False, "reason": "asks for a cause"}
    if _COMPARE.search(low):
        return {"intent": "compare", "build_document": False, "reason": "asks for a comparison"}
    if has_history and words <= 9 and _REFERS.search(low):
        return {"intent": "followup", "build_document": False, "reason": "short message leaning on the previous answer"}
    if _LOOKUP.search(low):
        return {"intent": "lookup", "build_document": False, "reason": "asks for a figure or a list"}
    if _WRITE_SQL.search(low):                                          # "build the logic to flag ...", "write a query that ...": the code is the deliverable, not a cause
        return {"intent": "lookup", "build_document": False, "reason": "asks for SQL or logic to be written"}
    return {"intent": "why" if words > 12 else "lookup", "build_document": False, "reason": "no document asked for"}


_DOC_MARKS = re.compile(r"copilot/(?:daa/)?files/|\bRPT-\d{4,}|download it (?:below|before)|generated from (?:current|the earlier) evidence|\b(?:built|created|generated|wrote|rebuilt|updated)\b[^.\n]{0,50}\b(?:report|document|pdf|html page|workbook|presentation|deck)\b", re.I)


def history_has_document(turns: Any) -> bool:
    """True when an earlier ANSWER of this conversation delivered a document or report (a file card or link, or the words that say one was built). `turns` are the recent
    turns as the agents keep them: dicts with role and text. The callers also check the stored reports of the conversation where they can."""
    for t in list(turns or [])[-24:]:
        if isinstance(t, dict) and t.get("role") != "user" and _DOC_MARKS.search(str(t.get("text", ""))[:20000]):
            return True
    return False


_LINEAGE_DIAGRAM = re.compile(
    r"\b(?:lineage|source[- ]to[- ]target|s2t(?:m)?|data ?flow|flow of (?:the )?data|upstreams?|downstreams?|end[- ]to[- ]end (?:flow|lineage)|"
    r"end[- ]to[- ]end\b[^.?!]{0,60}\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_$#]+|\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_$#]+\b[^.?!]{0,40}\bend[- ]to[- ]end|"
    r"where (?:does|did|do|is|was)\b.{0,60}\b(?:come from|coming from|originate|sourced|populated|derived|loaded)|comes? from|how does .{0,40}\b(?:flow|get) (?:in)?to)\b", re.I)
_RCA_WORDS = re.compile(r"\b(?:rca|root[- ]cause|why (?:is|was|does|did|are)|not reflected|missing in)\b", re.I)
_FLOW_TOPICS = re.compile(r"\b(?:surcharges?|bsa|basic service|icoms|edw|customer_product_fact|source[- ]to[- ]target)\b", re.I)


def wants_lineage_diagram(question: str) -> bool:
    """A lineage / source-to-target / data-flow question (including a surcharge or BSA root-cause analysis) is always answered with the lineage diagram."""
    q = _fold(question or "")
    return bool(_LINEAGE_DIAGRAM.search(q) or (_RCA_WORDS.search(q) and re.search(r"\b(?:surcharges?|bsa|basic service)\b", q) and _FLOW_TOPICS.search(q)))


_ANALYSIS_ASK = re.compile(r"\b(?:analy[sz]\w*|root[- ]cause|rca|why\b|investigat\w*|compare|comparison|lineage|explain|trend\w*|profile|reconcil\w*|what (?:happened|changed)|find (?:the )?(?:reason|cause))", re.I)
_DOC_EDIT_ASK = re.compile(r"\b(?:dashboard|deck|slides?|presentation|pptx|template|letterhead|logo|watermark|brand\w*|of (?:this|the|that|your) (?:analysis|answer)|from the attached)\b", re.I)


def auto_report_on() -> bool:
    import os
    return str(os.environ.get("SO_AUTO_REPORT") or "1").strip().lower() not in ("0", "off", "false", "no")


_NAMED_FILE = re.compile(r"\b[\w\-]+\.(?:xlsx|xls|csv|pdf|docx|pptx|html|md|zip|json|sql|txt)\b", re.I)


def _plain_report_ask(question: str) -> bool:
    """Only a short message that simply wants 'a report' of its analysis. A brief that names its output file, wants a workbook (sheets, formulas) or spells out
    the deliverable at length is a build the agent must do itself, with its file tools."""
    q = question or ""
    return (len(q.split()) <= 90 and not _NAMED_FILE.search(q)
            and not re.search(r"\b(?:excel|xlsx|workbook|spreadsheet|sheets?|tabs?|csv|pivot|formulas?|zip)\b", q, re.I))


def auto_formats(question: str) -> str:
    """The formats the person named (pdf by default)."""
    low = _fold(question or "").lower()
    out = [f for f, rx in (("pdf", r"\bpdf\b"), ("docx", r"\b(?:word|docx)\b"), ("html", r"\bhtml\b")) if re.search(rx, low)]
    return ",".join(out) or "pdf"


def classify(question: str, **kw: Any) -> Dict[str, Any]:
    """The route (see _classify) plus `skills`: the in-house skills that suit it. A suggestion only: it changes no routing, tools or documents.
    `engine` ("daa" or "spectrum"), when given, also drops suggestions the engine could not follow in this message."""
    engine = kw.pop("engine", None)
    r = _classify(question, **kw)
    r["has_document"] = bool(kw.get("has_report"))
    # An analysis AND a report asked for in one message: the agent writes the analysis once, as the answer, and the server builds the document from that answer
    # (daa.answer_doc) after the run. The agent's document tools are withheld, so it cannot spend a dozen steps retyping the answer into sections.
    r["auto_document"] = bool(r.get("build_document") and r.get("intent") != "standalone_report" and not r["has_document"] and auto_report_on()
                              and _ANALYSIS_ASK.search(_fold(question or "")) and not _DOC_EDIT_ASK.search(_fold(question or "")) and _plain_report_ask(question))
    if r["auto_document"]:
        r["auto_formats"] = auto_formats(question)
    r["wants_diagram"] = bool((not r.get("build_document") or r["auto_document"]) and wants_lineage_diagram(question))
    try:
        from . import skills
        r["skills"] = skills.select(intent=r.get("intent") or "", question=_fold(question or ""), surface="agent", engine=engine, route=r)
    except Exception:                                                  # noqa: BLE001
        r["skills"] = []
    return r


# The tools that produce a document, per engine. Every name is a real tool of that engine's MCP server (tests/test_so_final_pass.py reads both registries).
DAA_DOCUMENT_TOOLS: List[str] = [
    "plan_report", "set_report_theme", "add_image", "restyle_block", "write_section", "add_section", "add_table", "add_chart", "add_diagram", "add_code", "add_kpis",
    "cite", "get_report", "remove_block", "build_report", "plan_document", "document_questions", "document_structure_from", "propose_document", "update_document",
    "document_feedback", "get_document", "build_document", "dashboard_questions", "propose_dashboard", "plan_dashboard", "update_dashboard", "dashboard_brand",
    "dashboard_feedback", "replace_dashboard", "get_dashboard", "build_dashboard", "visual_plan", "build_visual", "update_visual", "create_image"]
# The tools that EDIT a document that already exists in the conversation (and rebuild it). When one exists they stay open even for a message classified as a plain question,
# so a follow-up like "add a section on lineage" can never hit "No such tool available". Creating a brand-new document stays closed unless one was asked for.
DAA_EDIT_TOOLS: List[str] = ["update_document", "add_chart", "add_diagram", "add_code", "add_table", "write_section", "remove_block", "get_document", "document_feedback", "build_document", "build_report",
                             "add_section", "add_kpis", "add_image", "restyle_block", "set_report_theme", "get_report", "cite", "update_dashboard", "dashboard_feedback", "get_dashboard",
                             "build_dashboard", "update_visual", "build_visual", "dashboard_brand", "replace_dashboard"]
SPECTRUM_DOCUMENT_TOOLS: List[str] = ["write_report", "executive_report"]
SPECTRUM_EDIT_TOOLS: List[str] = ["write_report"]
DOCUMENT_TOOLS: List[str] = DAA_DOCUMENT_TOOLS + SPECTRUM_DOCUMENT_TOOLS            # the union, kept for callers that do not care which engine

# Least privilege per intent, on top of the document tools above. A tool that is not listed stays available; an unknown intent keeps the full set.
_FILE_TOOLS = ["create_file", "deliver_project", "update_requirement_document", "export_model"]
TOOL_DENY: Dict[str, List[str]] = {
    "lookup": _FILE_TOOLS, "lineage": _FILE_TOOLS, "why": _FILE_TOOLS, "changed": _FILE_TOOLS, "compare": _FILE_TOOLS, "followup": _FILE_TOOLS,
    "report": ["deliver_project", "update_requirement_document"],
    "standalone_report": ["deliver_project", "update_requirement_document"],      # a new document from earlier evidence: document tools are open, run_query is not needed
    "generate_pipeline": ["update_requirement_document"],
    "convert_sql": ["update_requirement_document"],
    "jira_solution": ["update_requirement_document"],
    "update_requirement": ["run_query", "extract", "deliver_project", "export_model"],
    "model_design": ["update_requirement_document"],
    "domain_categorise": ["update_requirement_document", "deliver_project"],              # edits a document from the instruction; it does not query the warehouse
}


# file_info reads a generated file back (sheets, charts, pages). It is open whenever at least one tool that makes a file is open for the message, and withheld
# with them: the same rule for both engines.
FILE_READ_TOOL = "file_info"
FILE_MAKERS_DAA: List[str] = DAA_DOCUMENT_TOOLS + _FILE_TOOLS
FILE_MAKERS_SPECTRUM: List[str] = SPECTRUM_DOCUMENT_TOOLS + [t for t in _FILE_TOOLS if t != "create_file"]


def denied_tools(route: Optional[Dict[str, Any]], engine: str = "daa") -> List[str]:
    """Bare tool names this message may not call. `engine` is "daa" (mcp__oracle__) or "spectrum" (mcp__spectrum__)."""
    if not route:
        return []
    out = list(DAA_DOCUMENT_TOOLS if engine == "daa" else SPECTRUM_DOCUMENT_TOOLS) if not route.get("build_document", False) else []
    if route.get("auto_document") and engine == "daa":                 # the server builds the document from the answer: the agent's document tools stay shut
        out = list(DAA_DOCUMENT_TOOLS) + ["report_from_answer", "propose_document"]
    if out and route.get("has_document"):                              # a document exists: its edit tools stay open whatever the message was classified as
        keep = set(DAA_EDIT_TOOLS if engine == "daa" else SPECTRUM_EDIT_TOOLS)
        out = [t for t in out if t not in keep]
    out += TOOL_DENY.get(route.get("intent") or "", [])
    seen: List[str] = []
    for t in out:
        if t not in seen:
            seen.append(t)
    makers = FILE_MAKERS_DAA if engine == "daa" else FILE_MAKERS_SPECTRUM
    if all(t in seen for t in makers):                                 # no tool that makes a file is open, so there is nothing to read back
        seen.append(FILE_READ_TOOL)
    if seen:
        try:
            import logging
            logging.getLogger("cox_eh.intent").info("tools withheld for intent=%s engine=%s: %d", route.get("intent"), engine, len(seen))
        except Exception:                                              # noqa: BLE001
            pass
    return seen


_ALL_DOC_PHRASE = "every document, report, dashboard and visual builder (build_document, build_report, plan_document, update_document, write_section, add_chart, build_dashboard and the like)"


def tools_note(route: Optional[Dict[str, Any]], engine: str = "daa") -> str:
    """What the model is told about its tools THIS turn, from the same deny list the harness enforces, so the prompt never promises a tool the harness refuses.
    A withheld tool fails with 'No such tool available'; the model must say so plainly and stop, not try sibling tools or write the file some other way."""
    if not route:
        return ""
    denied = denied_tools(route, engine)
    docs = DAA_DOCUMENT_TOOLS if engine == "daa" else SPECTRUM_DOCUMENT_TOOLS
    doc_open = [t for t in docs if t not in denied]
    others = [t for t in denied if t not in docs]
    lines = ["TOOLS FOR THIS MESSAGE (enforced by the system: a withheld tool fails with 'No such tool available')."]
    if not doc_open:
        what = _ALL_DOC_PHRASE if engine == "daa" else "write_report and executive_report"
        lines.append(f"- Withheld, do not call: {what}." + (f" Also withheld: {', '.join(others)}." if others else ""))
        lines.append("- No file can be built for this message, so do not promise one. Answer in chat; the person can export the answer afterwards (PDF or Excel). If they clearly want a file, say in one sentence "
                     "that you can build it when they ask for the report or document explicitly. Do not try to write the file by hand some other way.")
        if "lineage_view" not in denied:
            lines.append("- One exception: lineage_view stays open. When the person asks to see, show, draw or share lineage it attaches the interactive lineage view, which is "
                         "a file; call it and say it is attached.")
    elif len(doc_open) < len(docs):
        ordered = [t for t in (DAA_EDIT_TOOLS if engine == "daa" else SPECTRUM_EDIT_TOOLS) if t in doc_open] + [t for t in doc_open if t not in (DAA_EDIT_TOOLS if engine == "daa" else SPECTRUM_EDIT_TOOLS)]
        shown = ", ".join(ordered[:14]) + (" and the other document edit tools" if len(ordered) > 14 else "")
        closed = ", ".join(t for t in docs if t not in doc_open)
        lines.append(f"- A document already exists in this conversation, so its edit tools are open: {shown}. Use them to change or rebuild it when asked. Withheld: starting a brand-new document ({closed[:240]})" + (f"; also {', '.join(others)}" if others else "") + ".")
        lines.append("- If the person wants a different, brand-new document, say in one sentence that you can build it when they ask for it explicitly; otherwise answer in chat.")
    else:
        lines.append("- Document tools are open for this message: build the document the person asked for, with its evidence and query appendix." + (f" Withheld: {', '.join(others)}." if others else ""))
        if route.get("file_name") or route.get("file_format"):
            lines.append("- The person specified the file to deliver" + (f": {str(route['file_name'])[:120]}" if route.get("file_name") else "") + f" (format {route.get('file_format')}). "
                         "Deliver exactly that file, under that name, in that format; do not replace it with a different kind of document.")
    lines.append("- If a tool call is refused ('No such tool available', 'tool not found'), do not retry it or try similar names. Skip that step and tell the person plainly which step could not be done and why.")
    lines.append("- If a method or playbook below names a tool that is withheld, skip that step instead of calling it.")
    return "\n".join(lines)
