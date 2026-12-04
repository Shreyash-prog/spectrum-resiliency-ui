// Slash intents for requirement-to-code, SQL conversion, document updates, Jira solutions, data modeling and domain categorisation (the last two mirror modeling.SLASH_ENTRIES in the backend). Same shape as SLASH in agentSpace.tsx; the integrator
// spreads CODE_SLASH into SLASH. Each prefix starts a sentence the intent router recognises (see backend/app/copilot/intent_router.py).
export type CodeSlash = { cmd: string; label: string; hint: string; prefix: string; example: string }

export const CODE_SLASH: CodeSlash[] = [
  { cmd: '/pipeline', label: 'Pipeline code', hint: 'SQL and project files from a requirement, for your platform', prefix: 'Generate the pipeline code for ',
    example: 'Generate a dbt model and tests for the attached S2T mapping, on Snowflake' },
  { cmd: '/convert', label: 'Convert SQL', hint: 'Oracle to BigQuery, Snowflake, Databricks, Redshift and more, with a list of what needs a person', prefix: 'Convert this SQL to ',
    example: 'Convert this Oracle SQL to BigQuery' },
  { cmd: '/update', label: 'Update requirement', hint: 'Change an attached Word or Excel document; you get a new file with the changes marked', prefix: 'Update the attached requirement document: ',
    example: 'Update the attached requirement document: change the target schema of CUSTOMER to EDW' },
  { cmd: '/solution', label: 'Jira solution', hint: 'Read a ticket in depth and get options, a recommendation, the design and the code', prefix: 'Give me a full solution for ',
    example: 'Give me a full solution for DATA-412 on Databricks' },
  { cmd: '/model', label: 'Design a model', hint: 'Subject areas, entities and relationships from a requirement or the catalog, with documents for your modeling tool', prefix: 'Design a data model for ',
    example: 'Design a data model for the attached requirement, star schema, and export the data dictionary' },
  { cmd: '/categorise', label: 'Categorise tables', hint: 'Subject area and sensitivity for tables and columns, with evidence and confidence', prefix: 'Categorise the tables in schema ',
    example: 'Categorise the tables in schema CHARTER by domain and sensitivity' },
]
