"""
Intent engine: what the user wants delivered, whether they said it with the right keywords or not.

A request arrives in one of two shapes. Specific ("profile EDW_DW.FACT_SALES by LOAD_DT, null counts per
partition, heatmap, PDF") names the task, the objects and the outputs; the keyword matcher in intake.py reads it
directly. Generic ("have a look at this table and tell me if anything is off", "I need something for my manager
on last month's activations", "turn this mapping into something the developers can build", "can we trust these
numbers before the release?") names none of the keywords but intends a concrete deliverable just the same.

This module scores every intent from three kinds of evidence -- explicit keywords, paraphrase patterns (the
generic ways people ask for each thing) and context (what is attached, what objects are named, who the output
is for, time words, follow-up wording) -- and translates the winner into:
  * task types for the rest of the engine (playbooks, orchestrator profile, clarify checks)
  * numbered action items: what to produce, how (which tools), the output, and the check that proves it
  * the assumptions a generic request forces (window, grain, format, audience) so they are stated, not hidden
  * at most a few multiple-choice questions, only when two readings lead to materially different deliverables
  * search terms for objects the user described in business words rather than table names
  * a "done when" list the answer must satisfy

Everything is deterministic and fast (no model calls, no database calls); the result is rendered into the brief
under "Request understanding" and kept on the message for the UI and audit. The model reads it as the intake's
reading, not as orders: when the question plainly reads differently it follows the question and says so.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

# --------------------------------------------------------------------------- #
# Vocabulary
# --------------------------------------------------------------------------- #

# Paraphrase patterns: regexes over the lower-cased question; weight ~ how strongly the phrase implies the intent.
# They deliberately avoid the explicit keywords (those are in intake.TASK_WORDS) and cover the generic wording.
PARAPHRASES: Dict[str, List[Tuple[str, float]]] = {
    "dashboard": [
        (r"\b(one|single) (?:page|screen|view|place)\b.*\b(?:all|every|the key|the main|several|multiple|a few)\b", 3.0), (r"\b(?:all|everything|the key numbers?|the main numbers?) (?:in|on|at) one (?:page|screen|view|place|glance)\b", 3.0),
        (r"\bat a glance\b", 2.0), (r"\b(?:several|multiple|a few|a set of|bunch of) (?:charts|graphs|visuals|panels|tiles|widgets)\b", 2.5), (r"\b(?:kpi|kpis|scorecard|score card|cockpit|control (?:panel|tower)|command cent(?:er|re))\b", 3.0),
        (r"\b(?:monitor|keep an eye on|track|watch)\b.*\b(?:daily|every day|over time|going forward|regularly|each morning)\b", 2.5), (r"\b(?:something|a page|a view) (?:i|we|the team) can (?:keep open|refresh|check (?:daily|every day|each morning)|filter|click (?:through|around))\b", 3.0),
        (r"\boverview (?:page|screen|view)\b", 2.5), (r"\b(?:status|health|ops|operations) (?:page|board|view|screen)\b", 2.5), (r"\b(?:tiles?|widgets?|cards?) (?:for|with|showing)\b", 2.0),
    ],
    "profile": [
        (r"\b(anything|something|what(?:'s| is)) (?:is |are |seems |looks )?(?:off|wrong|odd|weird|strange|fishy|unusual|broken|not right|amiss)\b(?![^.?!]{0,40}\b(?:sql|query|queries|logic|mapping|join|rule|rules)\b)", 3.0),
        (r"\b(?:been|is|are|looks?|seems?|gets?|getting) (?:a bit |a little |kind of |kinda |really |very )?(?:weird|odd|strange|off|funny|flaky|erratic|inconsistent|unreliable|patchy|spotty)\b(?![^.?!]{0,40}\b(?:sql|query|queries|logic|mapping)\b)", 3.0),
        (r"\bsince (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|yesterday|last (?:week|month|night|run|load|release)|the (?:weekend|release|migration|cutover|upgrade))\b", 1.5),
        (r"\b(?:help|hand) (?:me )?with (?:something|an issue|a problem|a question) (?:on|about|with|in) (?:the |this |our )?\w+ (?:table|feed|load|data)\b", 1.5),
        (r"\b(look|looks|looking|looked) (?:ok|okay|right|fine|good|healthy|normal|reasonable)\b", 2.5),
        (r"\b(can|could|should) (?:we|i) trust\b", 3.0), (r"\btrust(?:worthy)?\b.*\b(table|data|numbers|feed|load)\b", 2.0),
        (r"\bhave a look (?:at|into|over)\b", 1.5), (r"\btake a look (?:at|into)\b", 1.5), (r"\bcheck (?:on|out|over)? ?(?:this|the|that) (?:table|data|feed|load|file)\b", 2.0),
        (r"\b(?:is|are) (?:the|this|that) (?:data|table|feed|load|numbers) (?:ok|okay|fine|right|complete|clean|good|healthy|reliable|correct)\b", 3.0),
        (r"\bhow (?:is|are|has|have) (?:the )?(?:data|loads?|feed|volumes?|rows?) (?:been )?(?:coming in|arriving|loading|landing|doing|looking|behaving|trending)\b", 3.0),
        (r"\b(?:lately|recently|these days|this week|past few|last few)\b.*\b(?:load|data|rows|volume|feed|table)\b", 1.5),
        (r"\b(?:load|data|rows|volume|feed|table)\b.*\b(?:lately|recently|these days|this week|past few|last few)\b", 1.5),
        (r"\b(?:went|gone|going) (?:down|up|flat|quiet|missing)\b", 2.0), (r"\b(?:dropped|jumped|spiked|fell|surged|plunged|doubled|halved)\b", 2.0),
        (r"\b(?:gaps?|holes?|missing (?:days|dates|partitions|rows|data|values)|empty (?:columns?|partitions?|days?))\b", 2.5),
        (r"\b(?:blank|empty|unpopulated|not populated|populated)\b", 1.5), (r"\bhealth\b", 2.0), (r"\bsanity\b", 2.0),
        (r"\b(?:stale|fresh(?:ness)?|up to date|current|latest load|last load(?:ed)?)\b", 2.0),
        (r"\b(?:dupli|duplicate|duplicates|double counted|double-counted)\b", 2.0), (r"\b(?:complete|completeness|coverage)\b", 1.5),
        (r"\b(?:tell|let) me (?:about|what you (?:see|find|think))\b.*\b(?:table|data|feed)\b", 1.5),
        (r"\bexplore\b", 1.5), (r"\bget to know\b", 2.0), (r"\bwhat(?:'s| is) in (?:this|the|that) table\b", 2.5), (r"\bunderstand (?:this|the|that) table\b", 2.0),
        (r"\b(?:before|ahead of) (?:the )?(?:release|go-?live|cut-?over|deployment|sign-?off)\b.*\b(?:data|table|numbers)\b", 1.5),
    ],
    "change_impact": [
        (r"\bwhat (?:would|will|could|might) (?:happen|break|change|be affected)\b", 3.0), (r"\bif we (?:drop|remove|rename|change|alter|modify|deprecate|retire|add|widen|shrink|split|merge)\b", 3.0),
        (r"\b(?:who|what) (?:uses|reads|depends on|consumes|relies on|feeds off|is fed by)\b", 2.5), (r"\b(?:safe|ok|okay) to (?:drop|remove|change|rename|alter|retire|deprecate)\b", 3.0),
        (r"\b(?:knock-?on|side effects?|collateral|fallout|repercussions?)\b", 2.5), (r"\b(?:where|what) (?:else )?(?:is|are) (?:this|these|that|it) (?:used|referenced|read|consumed)\b", 2.5),
        (r"\b(?:this|the|that) (?:cr|change|ticket|story|request)\b.*\b(?:do|does|mean|touch|hit)\b", 1.5), (r"\bwhat does (?:this|the) (?:cr|change|ticket) (?:do|mean|touch|hit)\b", 2.5),
        (r"\bretir(?:e|ing)\b", 1.5), (r"\bdeprecat", 1.5), (r"\bsunset", 1.5), (r"\bswap(?:ping)? (?:out|the source)\b", 2.0),
    ],
    "sql_review": [
        (r"\b(?:does|do) (?:this|the|that|these) (?:make|makes) sense\b", 3.0), (r"\b(?:is|are) (?:this|the|that|these) (?:logic|rule|rules|calculation|derivation|mapping|join|filter|sql|query|transformation)s? (?:right|correct|sound|ok|okay|valid|reasonable)\b", 3.0),
        (r"\b(?:sanity|double)[- ]check (?:the|this|these) (?:logic|rules?|sql|queries|mapping|calculation)\b", 3.0), (r"\b(?:second|another) (?:pair of eyes|opinion|look)\b", 3.0),
        (r"\b(?:before|ahead of) (?:we|they|the team) (?:build|implement|code|develop|ship)\b", 2.0), (r"\b(?:anything|something) (?:wrong|off|missing) (?:with|in) (?:the|this|these) (?:logic|rules?|sql|mapping|queries)\b", 3.0),
        (r"\b(?:peer|design|code) review\b", 2.0), (r"\b(?:is|are) (?:this|it|the sql) (?:going to|gonna) work\b", 2.5), (r"\bwould (?:this|that|it) (?:work|give|produce|return)\b", 2.0),
        (r"\bwhat(?:'s| is) wrong with (?:this|the|my) (?:sql|query|logic|mapping)\b", 3.0), (r"\bwhy (?:does|is|would) (?:this|the|my) (?:sql|query) (?:return|give|show|fail)\b", 2.5),
        (r"\b(?:the|this|my|these|attached) (?:sql|query|queries|logic|mapping|rules?)\b[^.?!]{0,60}\b(?:wrong|off|don't add up|doesn't add up|not adding up|don't tie|doesn't tie|incorrect|broken|suspicious|fishy)\b", 3.0),
        (r"\b(?:wrong|off|don't add up|doesn't add up|not adding up|don't tie|doesn't tie|incorrect|broken|suspicious|fishy)\b[^.?!]{0,60}\b(?:the|this|my|these|attached) (?:sql|query|queries|logic|mapping|rules?)\b", 3.0),
    ],
    "qa_sql": [
        (r"\bhow (?:do|would|can|should) (?:we|i|they) (?:test|verify|check|validate|prove|confirm|sign off)\b", 3.0),
        (r"\b(?:make sure|ensure|confirm|prove|verify) (?:that )?(?:it|this|the (?:change|cr|load|data|numbers|fix)) (?:worked|works|is right|is correct|landed|went in|was applied|did what)\b", 3.0),
        (r"\b(?:after|once|post)[- ](?:the )?(?:release|deployment|deploy|go-?live|implementation|migration|cutover|cut-over|fix)\b", 2.5),
        (r"\b(?:acceptance|uat) (?:criteria|checks?|tests?|queries|scripts?)\b", 3.0), (r"\bsign[- ]?off\b", 2.0), (r"\bevidence\b", 1.5),
        (r"\b(?:before|after) (?:and|vs|versus) (?:after|before)\b", 2.5), (r"\bbefore/after\b", 2.5), (r"\bcheck(?:s|list)? (?:to|we can) run\b", 2.5),
        (r"\b(?:what|which) (?:should|do) (?:we|i) (?:check|verify|look at|compare)\b.*\b(?:after|once|release|deploy)", 2.5),
        (r"\b(?:tie|ties|tying) out\b", 2.5), (r"\b(?:numbers|totals|counts) (?:add up|tie|match|agree|reconcile)\b", 2.5), (r"\bcontrol totals?\b", 2.5),
        (r"\b(?:prove|verify|confirm|show|demonstrate|check) \b[^.?!]{0,40}\b(?:afterwards|after(?:ward)?|later|once (?:it|this|the)|post[- ]?(?:release|deploy|go-?live))\b", 3.0),
        (r"\bnothing (?:regressed|broke|is broken|has broken|changed (?:that|which) shouldn't|got worse|slipped)\b", 3.0), (r"\bregress(?:ed|ion|ions)?\b", 2.0), (r"\bgo(?:ing)?[- ]live\b", 1.0),
    ],
    "etl_build": [
        (r"\bturn (?:this|the|these) (?:mapping|spec|document|sheet|requirements?|design)s? into\b", 3.0), (r"\bsomething (?:the )?(?:developers?|devs|team) can (?:build|implement|code|use|run)\b", 3.0),
        (r"\b(?:build|implement|code|develop|create|write|generate) (?:it|this|that|the (?:load|loads|pipeline|feed|flow|job|table population))\b", 2.5),
        (r"\bhow (?:do|would|should) (?:we|i) (?:populate|fill|feed|build|load|get the data into)\b", 3.0), (r"\bpopulate (?:the|this|that) (?:table|target)\b", 3.0),
        (r"\b(?:get|move|bring|push|land) (?:the )?data (?:from|into|to)\b", 2.0), (r"\bfrom (?:the )?(?:mapping|spec|design) (?:doc|document|sheet)\b", 1.5),
        (r"\b(?:ready|something) (?:for|to hand to) (?:the )?(?:developers?|devs|etl team|informatica team)\b", 3.0), (r"\bimplementation\b", 1.5), (r"\bload (?:steps?|order|sequence)\b", 2.5),
        (r"\b(?:stage|staging|intermediate) (?:it|the data|tables?)\b", 2.5), (r"\bend[- ]to[- ]end (?:load|flow|pipeline)\b", 2.5),
        (r"\bmapping (?:for|of) (?:the |a |our )?(?:new )?(?:table|fact|dim|dimension|target|load|feed)\b", 2.5), (r"\bnew (?:fact|dim|dimension|target|staging) table\b", 1.5),
        (r"\bwhat (?:do|should|can|would) (?:we|i) do with (?:this|it|that|the mapping|these|the spec)\b", 1.5), (r"\b(?:source|target) to (?:target|source) mapping\b", 2.5),
    ],
    "report": [
        (r"\bsomething (?:for|to (?:show|send|give|present to)) (?:my|the|our) (?:manager|boss|director|vp|leadership|leaders|stakeholders?|team|business|client|customer|steerco|steering)\b", 3.5),
        (r"\b(?:for|to) (?:my|the|our) (?:manager|boss|director|vp|leadership|leaders|stakeholders?|steerco|steering committee|exec|executives?|cio|cfo)\b", 2.5),
        (r"\b(?:share|send|present|circulate|forward|hand)(?:ing)? (?:it|this|that|with|to)\b", 1.5), (r"\b(?:meeting|review|stand-?up|town ?hall|presentation|readout|read-out)\b", 1.5),
        (r"\b(?:write|put|pull|draw) (?:it |this |that )?(?:up|together)\b", 3.0), (r"\bput (?:it|this|that|something) in writing\b", 3.0), (r"\bwritten (?:summary|version|form)\b", 2.5),
        (r"\b(?:formal|proper|full|complete|detailed|thorough|comprehensive) (?:write|summary|overview|analysis|assessment|review|picture)\b", 2.5),
        (r"\b(?:document|doc|paper|narrative|story|findings) (?:of|on|about|for)\b", 2.0), (r"\bexecutive summary\b", 3.0), (r"\btalking points\b", 2.5),
        (r"\b(?:so|that) (?:i|we) can (?:share|send|present|show|forward|circulate)\b", 3.0), (r"\bsomething (?:i|we) can (?:share|send|present|show|forward|circulate|print|attach)\b", 3.0),
        (r"\b(?:pages?|slides?)\b", 1.5), (r"\bdeliverable\b", 1.5),
    ],
    "visualize": [
        (r"\b(?:show|give|draw|paint) me (?:a )?(?:picture|visual|view|graphic)\b", 3.0), (r"\bvisual(?:ly|ise|ize|isation|ization)?\b", 2.0), (r"\bpictur(?:e|es)\b", 1.5),
        (r"\bas a (?:picture|visual|graphic|chart-like view|figure)\b", 3.0), (r"\b(?:trending|how .{0,30} (?:is|are) (?:trending|moving|developing|evolving))\b", 2.0),
        (r"\b(?:see|look at) (?:it|this|that|the trend|how it|how they) (?:over time|visually|on a timeline|as a picture)\b", 3.0), (r"\bover time\b", 1.0), (r"\bat a glance\b", 2.5),
        (r"\b(?:something|anything) (?:visual|graphical|to look at)\b", 3.0), (r"\bi(?:'m| am) a visual person\b", 3.0), (r"\beasier to (?:see|read|digest)\b", 2.0),
        (r"\b(?:timeline|trendline|curve|shape of)\b", 2.0), (r"\b(?:what|how) (?:does|do) (?:it|this|that|they) look (?:like )?(?:over|across|by|per)\b", 2.5),
    ],
    "file": [
        (r"\b(?:put|dump|drop|get|give|send|stick|throw) (?:it|this|that|them|these|the (?:rows|data|results?|list|output)) (?:in|into|to|as) (?:a |an )?(?:sheet|workbook|xls|tab|table i can|something i can open)\b", 3.0),
        (r"\b(?:something|a (?:file|version)) (?:i|we|they) can (?:open|download|keep|save|attach|email|mail|import|load|filter|sort|play with|work with)\b", 3.0),
        (r"\b(?:in|as|to) excel\b", 3.0), (r"\bexcel\b", 2.5), (r"\b(?:attach|attachment|download(?:able)?|offline|take (?:it )?away|hand[- ]?over)\b", 2.0),
        (r"\b(?:full|all|every|entire|complete) (?:rows|records|list|set|extract|dump|data)\b", 2.0), (r"\b(?:extract|dump|pull) (?:of|the|all|every)\b", 2.0),
        (r"\b(?:the )?script(?:s)? (?:for|to|that)\b", 2.0), (r"\bsave (?:it|this|that|them)\b", 2.5), (r"\bgive me the (?:sql|queries|query|statements?)\b", 2.0),
    ],
    "compare": [
        (r"\b(?:same|identical|equal|equivalent|in sync|aligned|consistent)\b.*\b(?:as|with|to|between|across)\b", 2.5), (r"\b(?:match(?:es|ing)?|line up|lines up|agree|agrees|tie out|reconcile)\b", 2.0),
        (r"\b(?:side by side|side-by-side|against each other|apples to apples)\b", 3.0), (r"\bwhat (?:changed|moved|shifted|differs|is different)\b", 2.5), (r"\bbetween (?:the )?(?:two|both|old|new|prod|uat|dev)\b", 2.0),
        (r"\b(?:old|new|previous|current|prior|this|last) (?:version|run|load|snapshot|month|week|quarter|year)\b.*\b(?:old|new|previous|current|prior|this|last) (?:version|run|load|snapshot|month|week|quarter|year)\b", 3.0),
        (r"\b(?:since|from) (?:last|the previous|yesterday|the last (?:run|load|release))\b", 2.0), (r"\b(?:drift(?:ed)?|diverg(?:e|ed|ence)|discrepanc(?:y|ies)|mismatch(?:es)?)\b", 2.5),
        (r"\b(?:prod|production) (?:vs|versus|and|against) (?:uat|dev|test)\b", 3.0), (r"\b(?:uat|dev|test) (?:vs|versus|and|against) (?:prod|production)\b", 3.0),
        (r"\b(?:old|new|previous|current|legacy) and (?:the )?(?:old|new|previous|current|legacy)\b", 3.0), (r"\b(?:give|return|produce|show|have) the same (?:counts?|numbers?|results?|totals?|rows?|values?|data)\b", 3.0),
        (r"\bthe same (?:counts?|numbers?|results?|totals?|rows?|values?)\b", 2.0), (r"\b(?:two|both) (?:tables?|views?|versions?|environments?|databases?|snapshots?|runs?|loads?|files?|sheets?)\b", 2.0),
    ],
    "explain": [
        (r"\bwalk me through\b", 3.0), (r"\b(?:what|how) (?:is|does|do) (?:this|the|that|these) (?:document|doc|file|spec|mapping|sheet|attachment|zip|workbook)s? (?:say|mean|do|contain|describe|cover|about)\b", 3.0),
        (r"\bsummari[sz]e (?:this|the|that|these|what)\b", 2.5), (r"\b(?:in (?:plain|simple) (?:english|terms|words))\b", 2.5), (r"\b(?:tl;?dr|gist|essence|key points|takeaways?)\b", 2.5),
        (r"\b(?:what|which) (?:tables?|columns?|objects?) (?:does|do|is|are) (?:this|it|the (?:doc|document|mapping|cr|change)) (?:touch|use|mention|reference|cover)\b", 2.5),
        (r"\bhelp me understand\b", 3.0), (r"\bmake sense of\b", 2.5), (r"\bwhat am i looking at\b", 3.0), (r"\bwhat(?:'s| is) (?:this|that|it) (?:for|about)\b", 2.5),
        (r"\b(?:don't|do not|can't|cannot|didn't|never) (?:really |quite |fully )?(?:understand|get|follow|know) (?:what|how|why|this|it|that)\b", 3.0),
        (r"\bwhat (?:is|are|does) (?:a |an |the )?[a-z]+_[a-z0-9_]+\b", 2.5), (r"\bcan you explain\b", 2.5), (r"\bexplain (?:what|how|why|this|it|that|the)\b", 2.5),
        (r"\b(?:what|which|where) (?:is|are) (?:the|this|that) (?:column|field|attribute|code|value|flag|status)s?\b.*\b(?:mean|for|used|stand for|represent)\b", 2.5),
        (r"\bwhat does (?:\w+ )?(?:column|field|flag|code|status|value) (?:\w+ )?(?:mean|represent|stand for|hold)\b", 3.0), (r"\bdefinition of\b", 2.5), (r"\bglossary\b", 2.5),
    ],
    "lineage": [
        # the plain word is the ask: "give the lineage of EDW.CUSTOMER_DIM" is a lineage question, never a load build from a mapping document
        (r"\blineage\b", 3.5), (r"\b(?:upstream|downstream) (?:of|for|from)\b", 3.0), (r"\bend[- ]to[- ]end (?:lineage|view|trace)\b", 3.0),
        (r"\bwhere (?:does|do|did|is|are) .{0,60}?\b(?:come from|coming from|originate|sourced from|get (?:loaded|populated|sourced|derived)|get its)\b", 3.5),
        (r"\b(?:what|which|who) (?:feeds|populates|loads|sources|produces|writes|builds|fills|updates) \b", 3.5), (r"\b(?:source|origin) of (?:this|the|that|these)\b", 3.0),
        (r"\b(?:how|where) (?:is|are|does|do) (?:this|the|that|it|they) (?:derived|calculated|computed|populated|loaded|sourced|built|generated)\b", 3.0),
        (r"\b(?:trace|track) (?:it|this|that|the data|the number|the value|the column) (?:back|upstream|to its source|to the source)\b", 3.5), (r"\btrace back\b", 3.0),
        (r"\b(?:upstream|downstream) (?:of|from|tables?|sources?|objects?|feeds?)\b", 2.5), (r"\bdata flow (?:for|of|into|out of)\b", 2.5), (r"\bend[- ]to[- ]end (?:flow|path|journey)\b", 2.5),
        (r"\bwhich (?:views?|tables?) (?:sit|are|lie) (?:behind|under|underneath|on top of)\b", 3.0), (r"\bwhat(?:'s| is) (?:behind|under|underneath) (?:this|the|that) (?:view|table|number|report)\b", 3.0),
    ],
    "sql_write": [
        (r"\b(?:write|draft|craft|give|make|build|create|produce|generate) (?:me )?(?:a |an |the |some )?(?:sql|query|queries|select|statement|script)\b", 3.5), (r"\bquery (?:that|to|which|for)\b", 3.0),
        (r"\bsql (?:that|to|which|for)\b", 3.0), (r"\bhow (?:do|would|can|should) (?:i|we) (?:query|select|get|pull|fetch|retrieve|extract|find)\b.*\b(?:from|in|out of)\b", 2.5),
        (r"\b(?:the )?(?:select|sql|query) (?:statement|text|code)\b", 2.5), (r"\b(?:i|we) need (?:a |the )?(?:query|sql)\b", 3.0), (r"\bsomething (?:i|we) can run (?:in|on|against)\b", 3.0),
        (r"\b(?:in|using|with) (?:plain |pure |raw )?sql\b", 2.0), (r"\bjoin (?:\w+ ){0,3}(?:to|with|and) (?:\w+ ){0,3}(?:on|using)\b", 1.5),
    ],
    "analysis": [
        (r"\bwhy (?:is|are|did|does|do|has|have|would|was|were)\b", 3.0), (r"\bwhat(?:'s| is) (?:driving|behind|causing|going on with|happening (?:with|to))\b", 3.0), (r"\b(?:root cause|cause of|reason for|reasons? (?:why|behind))\b", 3.0),
        (r"\b(?:dig|drill|look) (?:into|deeper|down)\b", 2.5), (r"\b(?:break|split|slice|cut|group) (?:it |this |that |them )?(?:down |up )?(?:by|per|across|into)\b", 2.5), (r"\b(?:by|per) (?:region|market|state|channel|product|segment|customer|account|month|week|day|quarter|year|type|status|category|team|vendor|source)\b", 1.5),
        (r"\b(?:how (?:much|many|often|big|fast)|what share|what (?:portion|proportion|percentage|percent))\b.*\b(?:each|every|per|by|across)\b", 2.0), (r"\b(?:more|less|higher|lower|bigger|smaller|faster|slower) than (?:last|the previous|before|usual|expected|it used to)\b", 1.5),
        (r"\b(?:pattern|patterns|seasonal|seasonality|cycle|cyclical|correlat|relationship between)\b", 2.0), (r"\b(?:understand|explain|figure out|work out|find out) (?:what|why|where|how)\b", 2.0),
        (r"\b(?:insights?|takeaways?|learn(?:ings)?|story (?:in|behind))\b", 2.0), (r"\b(?:is it|are they) (?:getting|growing|shrinking|improving|worsening|better|worse)\b", 2.5),
        (r"\b(?:who|what|which) (?:is|are) (?:the )?(?:biggest|largest|smallest|top|bottom|worst|best|main|key|major)\b", 1.0),
    ],
    "lookup": [
        (r"^(?:how many|how much|what(?:'s| is) the (?:count|number|total|sum|average|max|min|latest|last|first|earliest))\b", 3.0), (r"\b(?:give|tell|show) me (?:the )?(?:number|count|total|value|list|rows|records)\b", 2.5),
        (r"^(?:is|are|does|do|did|has|have|was|were) (?:there|it|this|that|the|any)\b", 1.5), (r"\b(?:does|do|did) (?:\w+ ){0,4}(?:exist|have|contain|include)\b", 2.0),
        (r"\b(?:when (?:was|did|is)|what date|which date|as of)\b", 1.5), (r"\b(?:look ?up|lookup|find (?:the|a|an|me)|fetch|pull up|get me)\b", 2.0), (r"\b(?:just|only|quick(?:ly)?|simple|single) (?:the )?(?:number|count|total|value|answer|check)\b", 3.0),
        (r"^(?:list|show|give me|get me|name|enumerate) (?:me )?(?:all|the|every|each|any)?\b", 2.5), (r"\b(?:all|every|each) (?:the )?(?:tables?|views?|columns?|objects?|schemas?|partitions?|indexes?) (?:in|of|with|that|where|under|for)\b", 3.0),
    ],
}

# Keyword hits (intake.TASK_WORDS) are explicit evidence, except the weak words below, which are often context
# ("the CR", "a file", "the dashboard report") rather than the ask; lookup/analysis/explain keywords are loose by
# nature and never make a request "explicit" on their own.
WEAK_KEYWORDS = {"change_impact": {"cr ", "cr-", "chgid", "change request", "break"}, "file": {"file", "download"}, "report": {"report"}, "visualize": {"trend"},
                 "profile": {"nulls", "zeros", "unusual", "loaded into"}, "compare": {"match", "vs "}, "etl_build": {"workflow", "sessions", "lineage", "develop this"}}
STRONG_TYPES = {"etl_build", "change_impact", "sql_review", "qa_sql", "profile", "report", "file", "visualize", "compare", "dashboard"}


def lexical_hits(low: str) -> Dict[str, Dict[str, Any]]:
    """{type: {"words": [...], "strong": bool}} for every keyword family that matches (no fallback)."""
    from . import intake
    out: Dict[str, Dict[str, Any]] = {}
    low = intake._OBJECT_NAME.sub(" object ", low)                      # words inside an object name (CHARTER -> "chart") are not the ask
    for t, words in intake.TASK_WORDS.items():
        hit = [w for w in words if w in low]
        if hit:
            strong = t in STRONG_TYPES and any(w not in WEAK_KEYWORDS.get(t, set()) for w in hit)
            if not strong and t == "report" and re.search(r"\b(?:build|create|make|write|prepare|produce|generate|draft|compile|need|want|give me|put together|i'd like|would like)\b[^.?!]{0,30}\breport\b", low):
                strong = True                       # "build a report on ..." is the ask; "the dashboard report" is a reference
            if not strong and t == "file" and re.search(r"\b(?:as|into|to) (?:a |an )?(?:file|download)\b|\b(?:file|download) (?:of|with|containing)\b", low):
                strong = True
            if t == "dashboard":
                from .dashboard import planner as _dp
                strong = bool(_dp.dashboard_signal(low).get("explicit"))
            if strong and t == "file" and all(re.search(r"\b(?:attached|uploaded|this|the attached|in the|from the) (?:\w+ )?" + re.escape(w) + r"\b", low) for w in hit) \
                    and not re.search(r"\b(?:as|into|to|in) (?:a |an )?(?:new )?(?:" + "|".join(re.escape(w) for w in hit) + r")\b", low):
                strong = False                      # "the attached spreadsheet" is an input, not the file wanted
            out[t] = {"words": hit[:4], "strong": strong}
    return out


# Context signals: evidence that is not in the wording itself.
AUDIENCE = re.compile(r"\b(manager|boss|director|vp|leadership|leaders|stakeholders?|team lead|steerco|steering|exec(?:utive)?s?|cio|cfo|the business|business users?|auditors?|product owner)\b", re.I)
BREVITY = re.compile(r"\b(nothing fancy|quick(?:ly)?|just (?:a|the) (?:number|count|quick|rough)|rough(?:ly)?|ballpark|short(?: version)?|brief(?:ly)?|one-?liner|tl;?dr|in a nutshell|high[- ]level|at a high level)\b", re.I)
SHARE = re.compile(r"\b(share|send|present|circulate|forward|email|mail|attach|hand(?: it)? over|print|post|publish)\b", re.I)
FOLLOW_UP = re.compile(r"^(?:and|also|now|then|next|ok(?:ay)?,?|what about|how about|same (?:for|but|with|thing)|instead|plus|but|again|one more|likewise|ditto|do (?:that|the same|it)|repeat)\b|\b(?:as well|too|instead|the other (?:one|table|env|environment|database)|for (?:prod|uat|dev|ods|edw) (?:too|as well|instead)?)\s*[?.!]*$", re.I)
PRONOUN_ONLY = re.compile(r"^(?:[\w'’,-]+\s+){0,11}[\w'’,?.!-]+$")      # at most 12 words
GENERIC_OBJECT = re.compile(r"\b(this|that|the|these|those|it|them) (table|tables|data|dataset|feed|load|file|files|document|documents|doc|docs|sheet|mapping|cr|change|query|sql|view|report|numbers|figures)\b", re.I)
TIME_WORDS = {"lately": "last 30 days", "recently": "last 30 days", "these days": "last 30 days", "this week": "the current week", "past week": "last 7 days", "last week": "the previous calendar week",
              "this month": "the current month", "past month": "last 30 days", "last month": "the previous calendar month", "this quarter": "the current quarter", "last quarter": "the previous quarter",
              "this year": "year to date", "last year": "the previous calendar year", "ytd": "year to date", "year to date": "year to date", "past few weeks": "last 28 days", "last few weeks": "last 28 days",
              "past few months": "last 90 days", "last few months": "last 90 days", "past few days": "last 7 days", "last few days": "last 7 days", "today": "today", "yesterday": "yesterday", "overnight": "the last load"}
STOP = set("""a an the this that these those it its them they their there here of for to in on at by with from into onto out over under about as is are was were be been being am do does did
done have has had having can could should would will shall may might must need needs want wants wanted like please pls kindly thanks thank you me my mine our ours us we i you your yours he she
his her him and or but if then else so because while when where which who whom whose what why how all any some each every both few more most other another such no not nor only own same than too
very just also ever never now up down off again further once here there before after above below between through during against among within without along across behind beyond around
table tables data dataset feed load loads file files document documents doc docs sheet sheets mapping cr change query sql view views report numbers figures rows row columns column values value
give show tell let make get put take look see check find help something anything nothing everything someone anyone one ones thing things stuff kind sort bit lot lots much many
really quite pretty fairly rather somewhat kinda sorta maybe perhaps probably possibly basically actually literally honestly obviously clearly simply quickly quick fast asap soon
manager boss director vp leadership leaders stakeholder stakeholders team exec execs executive executives cio cfo auditor auditors owner
gives give given returns return shows show pulls pull fetch fetches lists list write writes written draft query queries sql select statement script
driving drives drive drop drops dropped jump jumps jumped spike spikes spiked fell fall falls rise rises rose trust trusted per each every across
can cannot could would should might must will shall may
doing going been being coming able want wants wanted know knows knew need needs needed something anything nothing fancy lately recently trending trend trends
picture visual visuals graphic chart charts graph graphs plot plots excel sheet spreadsheet pdf word docx csv number numbers count counts total totals
ok okay fine good great nice well right wrong best worst new old last next first latest recent recently lately current currently today yesterday tomorrow week month quarter year day days weeks months years
env environment database db schema prod uat dev ods edw oracle claude tool agent chat answer question questions ask asked""".split())


# --------------------------------------------------------------------------- #
# Deliverable templates
# --------------------------------------------------------------------------- #

def _subject_text(ctx: Dict[str, Any]) -> str:
    subs = ctx.get("subjects") or []
    if subs:
        return ", ".join(subs[:3]) + (" …" if len(subs) > 3 else "")
    terms = ctx.get("search_terms") or []
    if terms:
        return "the table(s) for '" + "', '".join(terms[:3]) + "' (find them with search_schema; confirm the choice in the answer)"
    if ctx.get("docs"):
        return "the objects named in the attached document(s)"
    return "the table(s) the question refers to (identify them first; say which you took)"


def _window_text(ctx: Dict[str, Any]) -> str:
    return ctx.get("window") or "the newest data available (window chosen from the data span; say which)"


def deliverables_for(intent: str, ctx: Dict[str, Any]) -> List[Dict[str, str]]:
    """Concrete action items for one intent. Each: what / how (tools) / output / check."""
    s = _subject_text(ctx)
    w = _window_text(ctx)
    fmt = ctx.get("formats") or []
    chat_only = ctx.get("no_files")
    D: List[Dict[str, str]] = []
    if intent == "dashboard":
        D += [
            {"what": f"The data behind the dashboard ({s}, {w}): one dataset per subject at the grain the panels need", "how": "extract (aggregated by day/week/month and the key dimensions), analyze for derived measures; keep each dataset under ~50k rows", "output": "datasets with a time column, 1-4 measures and 1-3 low-cardinality dimensions each", "check": "list_datasets shows them; totals reconcile with a direct COUNT/SUM"},
            {"what": "The design questions, asked ONCE before building (mandatory for a dashboard)", "how": "dashboard_questions -> ask_user(max_questions=5): purpose, data scope/measures/window, content & layout, look & feel, interactive vs static (recommended options marked; skip what the request settles)", "output": "answers (or the recommended defaults when NO QUESTIONS / no answer)", "check": "no dashboard is built before the answers or the wait; assumptions listed"},
            {"what": "The plan and the handoff check", "how": "propose_dashboard(answers) -> review the draft (titles, measures per panel, filters) -> plan_dashboard; read the handoff issues; update_dashboard until clean", "output": "a registered dashboard version with KPIs, panels, filters, theme, layout", "check": "handoff ok = true; every panel bound to an existing dataset and columns"},
            {"what": "The dashboard page", "how": "build_dashboard(dashboard_id) -> interactive HTML shown in the answer (expand / open in new tab / download)", "output": "the page plus a 2-4 line description of what it shows and the assumptions", "check": "KPIs, filters and cross-filter work (the runtime is tested); the answer invites changes"},
            {"what": "Feedback rounds to perfection", "how": "dashboard_feedback(dashboard_id, the user's words) maps and applies the changes ('dark', 'add a filter', 'swap chart 2 for a heatmap', 'target line at 500', 'previous period', 'drill region > channel', 'two per row', 'undo'); update_dashboard for what it could not map; then build_dashboard again; versions are kept", "output": "a new version per round with the diff ('what changed')", "check": "only what was asked changed; unmapped feedback is handled or asked about, never dropped"},
        ]
    elif intent == "profile":
        D += [
            {"what": f"Structure and loading pattern of {s}", "how": "profile_table (partitions, time axis, grain, rows per period) -- one call does the exploration", "output": "a short structural summary and the volume trend chart with the expected band", "check": "row counts per period reconcile with a direct COUNT(*) on the last two periods"},
            {"what": "Column health per period (nulls, zeros, negatives, sentinels, distinct counts) and category mix", "how": "the _health and _categories datasets from profile_table; detect_anomalies / compare_distributions on the suspicious ones", "output": "a null/zero heatmap by column and period and a findings table (severity, what, since when, expected vs actual)", "check": "every finding is backed by a query the user can re-run (cite query ids)"},
            {"what": "Judgement on each finding: defect, business event or expected (calendar, load schedule)", "how": "drill-down run_query on the top findings; documents if attached; ask_user only for what cannot be checked", "output": "ranked findings with a recommendation (fix / monitor / ignore) and the next check to run", "check": "no finding is reported without an expected value and the deviation from it"},
        ]
        if ctx.get("facet") == "trend":
            D.insert(0, {"what": f"Volume / value trend of {s} over {w}", "how": "profile_table or extract + detect_anomalies (seasonality, level shifts, change points)", "output": "a line chart with the expected band and anomaly marks, plus the dated list of shifts", "check": "the last point reflects the newest load; partial-load days are labelled"})
    elif intent == "change_impact":
        D += [
            {"what": "What the change touches (objects, columns, rules) as written in the CR / documents", "how": "document_outline, read_part, document_sql; sql_lineage on the SQL stages", "output": "a change inventory: object, column, kind of change, source statement", "check": "every item points at a document part or SQL statement"},
            {"what": "Downstream and upstream dependants in the database", "how": "related_tables, search_schema, check_objects, sql_lineage; measure with read-only counts where objects are visible", "output": "an impact matrix (object -> what breaks / must change / is unaffected, severity) and a lineage diagram", "check": "objects not visible from this database are listed as 'not verifiable here', not guessed"},
            {"what": "Risks and the order of work", "how": "judgement over the matrix; ask_user only for business decisions", "output": "ranked risks with mitigations and a suggested sequence", "check": "each risk names the evidence behind it"},
        ]
    elif intent == "sql_review":
        D += [
            {"what": "Rule-by-rule review of the logic against the definitions in the documents", "how": "document_outline, read_part, document_sql; describe_table on the objects; small read-only probes (run_query with FETCH FIRST) where possible", "output": "a findings table: rule / statement, verdict (correct / wrong / unclear), evidence, suggested fix", "check": "verdicts are tied to a document part and, where probed, a query id"},
            {"what": "Business-sense check of derivations, joins, filters and grain", "how": "compare the SQL grain and join keys with the catalog (describe_table, related_tables)", "output": "a list of logic risks (fan-out joins, dropped rows, wrong grain, date handling) with examples", "check": "every risk has a concrete example row or a query that would expose it"},
        ]
    elif intent == "qa_sql":
        D += [
            {"what": "Acceptance checks for the change / load: one read-only query per rule or CR line", "how": "documents (document_sql, read_part) -> rules; validate_sql on every query; run_query with limits to prove each runs", "output": "a QA SQL file (create_file kind=sql, documented per check) and a check matrix: check, expected result, what a failure means", "check": "every query was validated read-only and ran (or is marked 'cannot run here' with the reason)"},
            {"what": "Before/after control totals where the change moves numbers", "how": "run_query counts/sums on the affected objects now; the same queries are the after-check", "output": "a control-totals table with the queries behind it", "check": "totals reconcile with a direct count at the same grain"},
        ]
    elif intent == "etl_build":
        D += [
            {"what": "The load plan from the mapping documents: objects, dependency order, load type per step", "how": "etl_plan (pre-computed in the brief when documents are attached)", "output": "a numbered step list with the final table(s), staging objects and external sources", "check": "every step traces to a document part; cycles are reported, not hidden"},
            {"what": "Per step: DDL (if a new object), the load SQL and the validation SQL", "how": "etl_step(n) for each step; validate_sql read-only on every SELECT body", "output": "one SQL file per final table (create_file kind=sql) or an inline listing when short", "check": "every SELECT body was validated read-only against this database; objects not visible are flagged"},
            {"what": "Informatica design (PowerCenter + IDMC) for the developer", "how": "informatica_spec(step=0, save_as=...) for the project, then per step", "output": "the design spec file(s) and a lineage diagram", "check": "parameter file sections, job-control date handling and session order are present"},
        ]
    elif intent == "report":
        fmts = ", ".join(fmt) if fmt else "PDF (say if Word, Excel or HTML is wanted instead)"
        D += [
            {"what": f"The analysis the report is about ({s}, {w})", "how": "extract once at the right grain, analyze locally for the breakdowns; datasets cite their SQL automatically", "output": "the datasets behind every table and chart", "check": "totals reconcile with a direct COUNT/SUM; the window matches the request"},
            {"what": "The document plan, agreed once (Document Studio)", "how": "document_questions(request[, sample_doc]) -> ask_user ONCE (kind, structure, depth, look & brand, formats; skipped when the request settles them) -> propose_document -> plan_document (sections with a brief each; theme with palette_from / logo / watermark / header-footer images when asked)", "output": "a planned document (report_id) whose sections and briefs match the request or the sample structure", "check": "every section has a brief; structure.source names where the outline came from"},
            {"what": "The document itself, written for the audience named (" + (ctx.get("audience") or "technical reader") + ")", "how": "write_section per brief (finding, number, comparison, meaning) + add_kpis + add_chart + add_table (+ add_diagram / add_image) -> build_document", "output": f"a multi-section document in {fmts} with an executive summary first and the queries in the appendix; the build result says what is inside each file", "check": "handoff clean (no empty sections, briefs fulfilled, captions, citations); the capability notes per format are relayed"},
            {"what": "Feedback rounds", "how": "update_document(ops) for every change asked (rename / move sections, rewrite, brand, structure, formats; revert to a version) then build_document again", "output": "a new version per round with 'what changed'", "check": "only what was asked changed"},
        ]
    elif intent == "visualize":
        D += [
            {"what": f"The right picture of {s} over {w}", "how": "extract/analyze to the grain the picture needs; visual_plan(request, dataset) decides native (render_chart type) vs a D3 template (waterfall, bullet, calendar, bump, slope, dumbbell, network, chord, gantt, violin ...) vs custom script, and the encoding; build_visual (render_chart stays fine for a quick one-off)", "output": "1-3 visuals in the answer (chart type chosen for the question: trend -> line/area, composition -> stacked bar/treemap, two measures -> scatter, matrix -> heatmap, bridge -> waterfall, ranks over time -> bump ...)", "check": "axes labelled with units, title says what to notice, the data range matches the window; scripted/custom pages passed the Chromium QA"},
            {"what": "The one-paragraph reading of the picture", "how": "state the finding the chart shows and the number behind it", "output": "a short narrative under the chart", "check": "the narrative cites the same numbers as the chart"},
        ]
    elif intent == "file":
        kinds = ", ".join(fmt) if fmt else "Excel (xlsx) unless the content is SQL (then .sql) or a single flat list (then csv)"
        D += [
            {"what": f"The data or text to put in the file ({s})", "how": "extract (full rows are written from datasets) / the SQL text / the content", "output": "the dataset(s) or text", "check": "row counts stated; capped extracts say so"},
            {"what": f"One file in {kinds}", "how": "create_file (dataset references for xlsx/csv; charts as native Excel charts when asked); a document with sections (pdf/docx/md/html) goes through the Document Studio instead (document_questions -> plan_document -> build_document)", "output": "a download card in the answer; the answer names the file and what is in it", "check": "only the requested file(s); no intermediate files"},
        ]
    elif intent == "compare":
        D += [
            {"what": "Both sides at the same grain", "how": "extract each side (or the two snapshots/environments) with the same columns; analyze to align keys", "output": "two datasets plus a diff dataset (only in A, only in B, changed with old/new values)", "check": "key uniqueness confirmed on both sides; counts of each side stated"},
            {"what": "The differences first, then what they mean", "how": "render_chart for the magnitude of differences when useful; a table of the top differences", "output": "a difference summary (counts, biggest movers) and the judgement (expected / defect / unknown)", "check": "every difference is reproducible from the cited queries"},
        ]
    elif intent == "explain":
        D += [
            {"what": "A plain-language explanation of the document / object / value asked about", "how": "document_outline + read_part / search_documents for documents; describe_table + sample_values + search_schema comments for columns and codes", "output": "a short explanation with the source cited (document part or catalog comment); a small table of codes and meanings when relevant", "check": "every statement is traceable to a document part or catalog fact; unknowns are said to be unknown"},
        ]
    elif intent == "lineage":
        D += [
            {"what": f"Where {s} comes from and what depends on it", "how": "sql_lineage on views/SQL, related_tables, search_schema, document_sql on attached mappings; check_objects for upstream names", "output": "a lineage diagram (render_diagram) and a table: object -> sources (with the transformation in one line) -> consumers", "check": "objects not visible from this database are marked as such; nothing is inferred from names alone"},
        ]
    elif intent == "sql_write":
        D += [
            {"what": "The query the user described", "how": "describe_table / related_tables for exact columns and join keys; validate_sql; run_query with FETCH FIRST to prove it runs and show a sample", "output": "the SQL in a code block (and a .sql file only if asked), with a sample of the result and the row count", "check": "validated read-only; join grain stated; filters match the words of the request"},
        ]
    elif intent == "analysis":
        D += [
            {"what": f"The question answered with numbers: {ctx.get('question_short', 'the analysis asked for')}", "how": "find the tables (search_schema, related_tables), extract once at the right grain, analyze locally for the breakdowns / period-over-period / shares", "output": "the headline finding with its number, the comparison, and the breakdown table", "check": "totals reconcile; the window and filters are stated; capped extracts are flagged"},
            {"what": "The picture when a trend or comparison is involved", "how": "render_chart from the datasets", "output": "one or two charts that show the finding", "check": "chart titles say what to notice"},
        ]
    elif intent == "lookup":
        D += [
            {"what": "The number / list asked for", "how": "find the table (search_schema / describe_table), one or two run_query calls", "output": "the value with the query behind it and the as-of date of the data", "check": "the query filters match the request; the result is not capped (or the cap is stated)"},
        ]
    if chat_only:
        D = [d for d in D if "create_file" not in d["how"] and "build_report" not in d["how"] and "build_document" not in d["how"]] or D
    return D


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #

MATERIALLY_DIFFERENT = {
    frozenset({"dashboard", "report"}), frozenset({"dashboard", "lookup"}), frozenset({"dashboard", "file"}),
    frozenset({"qa_sql", "etl_build"}), frozenset({"qa_sql", "sql_review"}), frozenset({"etl_build", "sql_review"}), frozenset({"etl_build", "change_impact"}),
    frozenset({"report", "lookup"}), frozenset({"profile", "compare"}),
    frozenset({"lineage", "change_impact"}), frozenset({"sql_write", "file"}), frozenset({"explain", "sql_review"}), frozenset({"profile", "analysis"}),
}
INTENT_TO_TASK = {"lineage": ["lineage", "explain"], "sql_write": ["sql_write", "lookup"], "profile": ["profile"], "report": ["report"], "visualize": ["visualize"], "dashboard": ["dashboard", "visualize"],
                  "file": ["file"], "compare": ["compare"], "explain": ["explain"], "analysis": ["analysis"], "lookup": ["lookup"], "change_impact": ["change_impact"],
                  "sql_review": ["sql_review"], "qa_sql": ["qa_sql"], "etl_build": ["etl_build"]}
LABELS = {"dashboard": "an interactive dashboard (one page of KPIs and live panels)", "profile": "metadata exploration / data quality / trends", "change_impact": "change impact analysis", "sql_review": "review of mapping / SQL logic",
          "qa_sql": "QA / validation SQL for a change", "etl_build": "build the load (SQL + Informatica design)", "report": "a written report / document", "visualize": "a visual",
          "file": "a downloadable file", "compare": "a comparison / reconciliation", "explain": "an explanation of documents or objects", "lineage": "data lineage (where it comes from / what depends on it)",
          "sql_write": "a query written for the user", "analysis": "a data analysis with breakdowns", "lookup": "a direct lookup"}


def _score_paraphrases(low: str) -> Dict[str, Tuple[float, List[str]]]:
    out: Dict[str, Tuple[float, List[str]]] = {}
    for intent, pats in PARAPHRASES.items():
        total, ev = 0.0, []
        for pat, w in pats:
            m = re.search(pat, low)
            if m:
                total += w
                ev.append(m.group(0)[:40])
        if total:
            out[intent] = (total, ev[:4])
    return out


def _context_scores(low: str, docs: List[Dict[str, Any]], constraints: Dict[str, Any], lexical: List[str]) -> Dict[str, Tuple[float, List[str]]]:
    sc: Dict[str, List[Any]] = {}

    def add(intent: str, w: float, why: str) -> None:
        sc.setdefault(intent, [0.0, []])
        sc[intent][0] += w
        sc[intent][1].append(why)

    kinds = [str(d.get("kind") or "") for d in docs]
    has_sql = any(d.get("sql_statements") for d in docs)
    has_cr = any(d.get("change_ids") for d in docs)
    has_ddl = any(d.get("ddl_tables") for d in docs)
    has_mapping = any(k in ("spreadsheet", "mapping", "workbook", "sheet") for k in kinds) or any("mapping" in str(d.get("file_name", "")).lower() for d in docs)
    has_image = any(k == "image" for k in kinds)
    if docs:
        add("explain", 1.0, "documents attached")
        if has_cr:
            add("change_impact", 2.0, "change ids in the documents"); add("qa_sql", 1.0, "change ids in the documents")
        if has_sql or has_mapping:
            add("sql_review", 1.0, "SQL / mapping in the documents"); add("etl_build", 1.0, "SQL / mapping in the documents"); add("qa_sql", 0.5, "SQL in the documents")
        if has_ddl:
            add("etl_build", 1.0, "DDL in the documents"); add("profile", 0.5, "DDL in the documents")
        if has_image and not has_sql:
            add("explain", 1.0, "image attached")
    if AUDIENCE.search(low):
        add("report", 2.0, "an audience is named");
        if SHARE.search(low):
            add("report", 1.0, "to be shared")
    elif SHARE.search(low):
        add("report", 1.0, "to be shared"); add("file", 1.0, "to be shared")
    if constraints.get("formats"):
        f = constraints["formats"]
        if any(x in f for x in ("pdf", "html", "md")):
            add("report", 1.5, "document format named")
        if any(x in f for x in ("xlsx", "csv", "sql", "json", "txt")):
            add("file", 1.5, "file format named")
        if any(x in f for x in ("png", "jpeg", "svg")):
            add("visualize", 1.5, "image format named")
    if constraints.get("chart_types") or constraints.get("colors") or constraints.get("style"):
        add("visualize", 2.0, "chart look described")
    if constraints.get("time_window") or constraints.get("dates_mentioned"):
        add("analysis", 0.5, "time window named"); add("profile", 0.5, "time window named")
    if constraints.get("tables_named") and not docs:
        add("profile", 0.5, "a table is named"); add("lookup", 0.5, "a table is named")
    if constraints.get("columns_named"):
        add("explain", 0.5, "columns named"); add("sql_write", 0.5, "columns named")
    hits = lexical_hits(low)
    for t, h in hits.items():               # explicit keywords are the strongest evidence; weak/loose ones count as context
        if t in INTENT_TO_TASK:
            w_ = 4.0 if h["strong"] else (2.0 if t in STRONG_TYPES else 1.5)
            if t == "explain" and any(x in ("explain", "walk me through", "meaning of") for x in h["words"]):
                w_ = 3.0
            add(t, w_, "keyword: " + ", ".join(h["words"][:2]))
    if "?" in low and len(low.split()) <= 12 and not any(t in hits for t in STRONG_TYPES):
        add("lookup", 1.0, "short question")
    return {k: (v[0], v[1][:4]) for k, v in sc.items()}


def _search_terms(q: str, low: str, constraints: Dict[str, Any]) -> List[str]:
    """Business words that may name tables/columns the catalog can be searched for: runs of content words
    between stop words, in the order they appear ('billing transactions', 'south region', 'texas')."""
    if constraints.get("tables_named"):
        return []
    tokens = [re.sub(r"'s$", "", t) for t in re.findall(r"[a-z][a-z0-9_']*", low)]
    runs: List[List[str]] = [[]]
    for t in tokens:
        if t in STOP or len(t) < 3 or t.isdigit():
            if runs[-1]:
                runs.append([])
        else:
            runs[-1].append(t)
    terms: List[str] = []
    for r in runs:
        if not r:
            continue
        for i in range(0, len(r), 3):
            term = " ".join(r[i:i + 3])
            if term and term not in terms:
                terms.append(term)
    return terms[:5]


def _window(low: str, constraints: Dict[str, Any]) -> Optional[str]:
    if constraints.get("time_window"):
        return ", ".join(constraints["time_window"])
    for k, v in TIME_WORDS.items():
        if re.search(r"\b" + re.escape(k) + r"\b", low):
            return v
    return None


def _audience(low: str) -> Optional[str]:
    m = AUDIENCE.search(low)
    if not m:
        return None
    who = m.group(1).lower()
    if who in ("manager", "boss", "director", "vp", "leadership", "leaders", "exec", "execs", "executive", "executives", "cio", "cfo", "steerco", "steering"):
        return f"{who}: lead with the finding and the decision it supports; numbers rounded, method in an appendix"
    if who in ("the business", "business user", "business users", "client", "customer", "product owner", "po"):
        return f"{who}: plain language, no SQL in the body, definitions for every measure"
    if who in ("auditor", "auditors"):
        return "auditors: every number traceable to a query, exact figures, no rounding"
    return who + ": technical reader"


def _facet(low: str) -> Optional[str]:
    if re.search(r"\b(volume|volumes|rows per|row count|coming in|arriving|loading|trend|lately|recently|spike|dropped|jumped|fell|went down|gone down|went up)\b", low):
        return "trend"
    if re.search(r"\b(null|nulls|blank|empty|zero|zeros|populated|duplicate|sentinel|-1|unknown)\b", low):
        return "quality"
    if re.search(r"\b(partition|partitions|structure|columns|what's in|what is in|get to know|understand)\b", low):
        return "structure"
    return None


# --------------------------------------------------------------------------- #
# Main entry
# --------------------------------------------------------------------------- #

def infer(question: str, low: str, docs: List[Dict[str, Any]], constraints: Dict[str, Any], lexical_types: List[str],
          prior: Optional[Dict[str, Any]] = None, has_history: bool = False) -> Dict[str, Any]:
    """The request understanding (see the module docstring). `lexical_types` are intake's keyword task types;
    `prior` is the previous question's brief in this conversation (for follow-ups)."""
    hits = lexical_hits(low)
    explicit = [t for t, h in hits.items() if h["strong"]]
    para = _score_paraphrases(low)
    ctxs = _context_scores(low, docs, constraints, lexical_types)
    scores: Dict[str, float] = {}
    evidence: Dict[str, List[str]] = {}
    for src in (para, ctxs):
        for k, (v, ev) in src.items():
            scores[k] = scores.get(k, 0.0) + v
            evidence.setdefault(k, []).extend(ev)
    # a very generic "look at this" with a table named and nothing else leans to profile
    if not scores and (constraints.get("tables_named") or GENERIC_OBJECT.search(low)):
        scores["profile"] = 1.5; evidence["profile"] = ["an object with no specific ask"]
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    follow_up = _is_follow_up(low, explicit, para, prior, has_history)
    out: Dict[str, Any] = {"mode": "unclear", "primary": None, "intents": [], "evidence": {}, "follow_up": None}
    if follow_up:
        prev = (prior or {}).get("understanding") or {}
        prev_primary = prev.get("primary") or next((t for t in (prior or {}).get("task_types") or [] if t in INTENT_TO_TASK), None)
        if prev_primary:
            out["mode"] = "follow_up"
            out["primary"] = prev_primary
            out["follow_up"] = {"of": ((prior or {}).get("question") or "")[:160], "kept": "intent and subjects of the previous question", "changed": _what_changed(low)}
            ranked = [(prev_primary, 99.0)] + [(k, v) for k, v in ranked if k != prev_primary]
            evidence.setdefault(prev_primary, []).insert(0, "follow-up of the previous question")
    if out["mode"] != "follow_up":
        if explicit:
            out["mode"] = "explicit"
            # several explicit families: the task families outrank the output families (a profile "with a heatmap",
            # a report "as PDF and Excel"); the outputs become secondary deliverables below
            prio = ["etl_build", "change_impact", "sql_review", "qa_sql", "profile", "report", "compare", "file", "visualize"]
            out["primary"] = next((t for t in prio if t in explicit), explicit[0])
        elif ranked:
            top, second = ranked[0], (ranked[1] if len(ranked) > 1 else None)
            out["primary"] = top[0]
            if second and second[1] >= 0.7 * top[1] and frozenset({top[0], second[0]}) in MATERIALLY_DIFFERENT and top[1] >= 2.0:
                out["mode"] = "ambiguous"
            elif top[1] >= 2.0:
                out["mode"] = "inferred"
            else:
                out["mode"] = "unclear"
                out["primary"] = top[0]
        else:
            out["primary"] = "lookup" if ("?" in low and len(low.split()) <= 12) else "analysis"
    try:
        from .dashboard import planner as _dp
        sig = _dp.dashboard_signal(low)
        out["dashboard_explicit"] = bool(sig.get("explicit"))
        out["dashboard_implied"] = bool(sig.get("implied") or out["primary"] == "dashboard") and not sig.get("explicit")
        out["dashboard_evidence"] = sig.get("evidence") or []
    except Exception:  # noqa: BLE001
        pass
    total = sum(v for _, v in ranked) or 1.0
    out["intents"] = [{"id": k, "score": round(v, 1), "confidence": round(min(1.0, v / total if out["mode"] != "explicit" else (1.0 if k in explicit else v / total)), 2),
                       "why": evidence.get(k, [])[:4]} for k, v in ranked[:5]]
    if out["primary"] and out["primary"] not in [i["id"] for i in out["intents"]]:
        out["intents"].insert(0, {"id": out["primary"], "score": 0.0, "confidence": 0.3, "why": ["default reading"]})
    # secondary intents that add deliverables (a chart for an analysis, a file for a report ...) when clearly present
    secondary = [k for k, v in ranked if k != out["primary"] and v >= 3.0 and k in ("visualize", "file", "report", "compare") and frozenset({k, out["primary"]}) not in MATERIALLY_DIFFERENT][:2]
    out["secondary"] = secondary
    # context for the deliverables
    subjects = list(constraints.get("tables_named") or [])
    if follow_up and prior:
        for o in ((prior.get("subjects") or {}).get("in_this_database") or []):
            if o.get("name") and o["name"].lower() not in [s_.lower() for s_ in subjects]:
                subjects.append(o["name"])
        if not subjects:
            subjects = list(((prior.get("constraints") or {}).get("tables_named") or []))
    ctx = {"subjects": subjects, "search_terms": _search_terms(question, low, constraints) if not subjects and not docs else [], "docs": bool(docs),
           "window": _window(low, constraints), "formats": constraints.get("formats") or [], "no_files": bool(constraints.get("no_files")),
           "audience": _audience(low), "facet": _facet(low), "question_short": re.sub(r"\s+", " ", question).strip()[:120]}
    ctx["brevity"] = bool(BREVITY.search(low))
    out.update({"subjects": subjects, "search_terms": ctx["search_terms"], "window": ctx["window"], "audience": ctx["audience"], "facet": ctx["facet"], "brevity": ctx["brevity"]})
    items: List[Dict[str, str]] = []
    for it in [out["primary"]] + secondary:
        for d in deliverables_for(it, ctx):
            if d["what"] not in [x["what"] for x in items]:
                items.append(d)
    out["deliverables"] = [{"n": i + 1, **d} for i, d in enumerate(items[:7])]
    out["assumptions"] = _assumptions(out, ctx, constraints, low)
    out["questions"] = _questions(out, ranked, ctx, constraints, low)
    out["task_types"] = _task_types(out, explicit, secondary)
    out["done_when"] = _done_when(out, ctx)
    out["label"] = LABELS.get(out["primary"], out["primary"])
    return out


def _is_follow_up(low: str, explicit: List[str], para: Dict[str, Any], prior: Optional[Dict[str, Any]], has_history: bool) -> bool:
    if not has_history or not prior:
        return False
    if explicit:
        return False
    if FOLLOW_UP.search(low) and PRONOUN_ONLY.match(low.strip()):
        return True
    # short message whose only "object" is a pronoun and that names no table of its own
    if len(low.split()) <= 8 and GENERIC_OBJECT.search(low) and not re.search(r"\b[a-z_][\w$]*\.[a-z_][\w$]*\b", low) and not para:
        return True
    return False


def _what_changed(low: str) -> str:
    bits = []
    m = re.search(r"\b(prod|uat|dev|ods|edw|production)\b", low)
    if m:
        bits.append(f"environment/database: {m.group(1).upper()}")
    for k, v in TIME_WORDS.items():
        if re.search(r"\b" + re.escape(k) + r"\b", low):
            bits.append(f"window: {v}"); break
    m = re.search(r"\bby (\w+)\b", low)
    if m:
        bits.append(f"grouping: by {m.group(1)}")
    m = re.search(r"\b(?:for|on|about) ([a-z_][\w$]*\.[a-z_][\w$]*|[A-Z][A-Z0-9_]{3,})\b", low)
    if m:
        bits.append(f"object: {m.group(1)}")
    return "; ".join(bits) or "only what this message says differently (apply it to the previous question)"


def _assumptions(out: Dict[str, Any], ctx: Dict[str, Any], constraints: Dict[str, Any], low: str) -> List[str]:
    a: List[str] = []
    p = out["primary"]
    if out["mode"] in ("inferred", "ambiguous", "unclear"):
        a.append(f"The request is generic; it is read as {LABELS.get(p, p)} (state this reading in the first line of the answer and continue unless the user objects).")
    if not ctx["subjects"] and not ctx["docs"]:
        a.append("No table is named: identify the object(s) from the business words (search_schema, related_tables, search_past_queries) and name the choice; when several fit equally, ask once with options." if ctx["search_terms"] else "No object is named: take the subject from the conversation so far; if there is none, ask once.")
    if p in ("profile", "analysis", "visualize", "report", "compare") and not ctx["window"] and not constraints.get("dates_mentioned"):
        a.append("No time window: use the newest data and a window sized to the data span (e.g. 90 days daily, 24 months monthly); say which.")
    elif ctx["window"]:
        a.append(f"Time window read as {ctx['window']}.")
    if p == "report" and not ctx["formats"]:
        a.append("No format named for the document: document_questions asks (default by kind: PDF for reports/briefs, Word for memos/specs, Markdown for runbooks/READMEs); build only what was chosen.")
    if p == "dashboard":
        a.append("Dashboard: the design questions (dashboard_questions -> ask_user) are mandatory before building unless NO QUESTIONS is set; one HTML page, interactive unless asked otherwise.")
    if out.get("dashboard_implied"):
        a.append("The wording suggests a dashboard without saying so: confirm with the one-question MCQ in the brief before building one (otherwise deliver charts in the chat / a report as read).")
    if p == "file" and not ctx["formats"]:
        a.append("No file type named: Excel for data, .sql for SQL, csv for a single flat list.")
    if p == "visualize" and not constraints.get("chart_types"):
        a.append("No chart type named: choose by the question (trend -> line, composition -> stacked bar/treemap, matrix -> heatmap) and say why.")
    if p in ("qa_sql", "etl_build", "sql_review", "change_impact") and not ctx["docs"]:
        a.append("No document attached: work from the database catalog and what the question says; say what a mapping/CR document would add.")
    if ctx["audience"]:
        a.append(f"Audience: {ctx['audience']}.")
    if constraints.get("no_files"):
        a.append("Chat only: no files unless asked.")
    if ctx.get("brevity"):
        a.append("Keep it short: the user asked for something quick -- the answer in the chat with at most one visual; no document unless asked.")
    if p == "lookup" and out["mode"] != "explicit":
        a.append("Read as a direct lookup: answer with the number/list and the query; add a breakdown only if it is cheap.")
    return a


def _questions(out: Dict[str, Any], ranked: List[Tuple[str, float]], ctx: Dict[str, Any], constraints: Dict[str, Any], low: str) -> List[Dict[str, Any]]:
    """Clarify-format questions worth asking once (recommended option first). Empty when proceeding is cheap."""
    qs: List[Dict[str, Any]] = []
    if out.get("dashboard_implied"):
        from .dashboard import planner as _dp
        qs.append(_dp.confirm_question(out.get("dashboard_evidence") or []))
    if out["mode"] == "ambiguous" and len(ranked) >= 2:
        a, b = ranked[0][0], ranked[1][0]
        qs.append({"id": "intent", "question": "Which of these do you want delivered?", "why": "The request reads two ways and they produce different things.",
                   "options": [{"text": LABELS.get(a, a), "recommended": True}, {"text": LABELS.get(b, b)}, {"text": "Both"}]})
    return qs[:2]


def _task_types(out: Dict[str, Any], explicit: List[str], secondary: List[str]) -> List[str]:
    types: List[str] = []
    for it in [out["primary"]] + secondary + explicit:
        for t in INTENT_TO_TASK.get(it, [it]):
            if t not in types:
                types.append(t)
    return types or ["analysis"]


def _done_when(out: Dict[str, Any], ctx: Dict[str, Any]) -> List[str]:
    d = ["The first line of the answer says what was delivered (and, for a generic request, how it was read)."]
    for it in out["deliverables"]:
        d.append(f"{it['n']}. {it['check']}")
    if out["assumptions"]:
        d.append("Assumptions are listed under 'Assumptions' at the end; discrepancies under 'Discrepancies'.")
    return d[:9]


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

def render(u: Dict[str, Any], no_questions: bool = False) -> str:
    if not u:
        return ""
    mode = u.get("mode")
    head = {"explicit": "SPECIFIC request: the keywords say what is wanted; deliver exactly that.",
            "inferred": "GENERIC request: no explicit keywords; the intake inferred the intent below. Follow it unless the question plainly reads otherwise (then say how you read it).",
            "ambiguous": "GENERIC and AMBIGUOUS request: two readings lead to different deliverables (see the question to ask).",
            "unclear": "GENERIC request with weak signals: the reading below is a best guess; confirm it in the first line of the answer and proceed with the cheapest useful deliverable.",
            "follow_up": "FOLLOW-UP of the previous question: keep its intent and subjects, apply only what this message changes."}.get(mode, "")
    lines = ["## Request understanding", head]
    lines.append(f"Intent: {u.get('label')}" + (f" (also: {', '.join(LABELS.get(s, s) for s in u.get('secondary') or [])})" if u.get("secondary") else "") +
                 (f". Signals: {', '.join(u['intents'][0]['why'])}" if u.get("intents") and u["intents"][0].get("why") else ""))
    if u.get("dashboard_explicit") and u.get("primary") == "dashboard":
        lines.append("DASHBOARD requested explicitly: extract the data, then dashboard_questions -> ask_user(max_questions=5) (mandatory), propose_dashboard, plan_dashboard, build_dashboard; feedback via update_dashboard.")
    elif u.get("dashboard_implied"):
        lines.append("Possibly a dashboard (" + ", ".join(u.get("dashboard_evidence") or []) + "): confirm first (question below), then follow the dashboard steps if yes.")
    if u.get("follow_up"):
        f = u["follow_up"]
        lines.append(f"Previous question: \"{f['of']}\". Kept: {f['kept']}. Changed: {f['changed']}.")
    if u.get("subjects"):
        lines.append("Subjects: " + ", ".join(u["subjects"][:6]))
    elif u.get("search_terms"):
        lines.append("Objects described in business words -- search the catalog for: " + ", ".join(u["search_terms"]))
    if u.get("window"):
        lines.append("Window: " + u["window"])
    if u.get("audience"):
        lines.append("Audience: " + u["audience"])
    lines.append("Action items (deliver these, in this order; adapt when the data says otherwise):")
    for d in u.get("deliverables") or []:
        lines.append(f"{d['n']}. {d['what']}\n   how: {d['how']}\n   output: {d['output']}\n   check: {d['check']}")
    if u.get("assumptions"):
        lines.append("Assumptions to state (not to hide):")
        for a in u["assumptions"]:
            lines.append("- " + a)
    qs = u.get("questions") or []
    if qs:
        if no_questions:
            lines.append("Questions the intake would have asked (NO QUESTIONS is set: take the recommended option and say so): " +
                         "; ".join(f"{q['question']} -> {next((o['text'] for o in q['options'] if o.get('recommended')), q['options'][0]['text'])}" for q in qs))
        else:
            lines.append("Ask ONCE with ask_user before heavy work (the recommended option is marked; if the user does not answer, take it): ")
            for q in qs:
                lines.append(f"- {q['question']} [{' | '.join(o['text'] + (' (recommended)' if o.get('recommended') else '') for o in q['options'])}] -- {q['why']}")
    if u.get("done_when"):
        lines.append("Done when: " + " ".join(u["done_when"]))
    return "\n".join(lines)


def summary(u: Dict[str, Any]) -> Dict[str, Any]:
    """Compact form for the UI brief event."""
    if not u:
        return {}
    return {"mode": u.get("mode"), "intent": u.get("label"), "primary": u.get("primary"), "secondary": u.get("secondary") or [],
            "deliverables": [d["what"] for d in (u.get("deliverables") or [])][:5], "assumptions": (u.get("assumptions") or [])[:4],
            "questions": len(u.get("questions") or []), "follow_up": bool(u.get("follow_up")), "search_terms": u.get("search_terms") or []}
