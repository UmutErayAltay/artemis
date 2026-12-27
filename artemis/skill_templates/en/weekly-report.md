---
name: weekly-report
description: Turns the week's work, open items, and daily summaries into a short weekly report for a manager.
---
When the user asks for a weekly report:

1. Check open and in-progress items with memory_open_work.
2. Call daily_summary_read for each of the last seven days (day: YYYY-MM-DD). Skip days with no summary; never fabricate.
3. If needed, check conversation_history to fill in what was done this week.
4. Structure the report under four headings:
   - Completed
   - In progress (one-sentence status each)
   - Blockers and pending decisions
   - Top three priorities for next week
5. At most five bullets per heading. Short, plain English; quantify measurable outcomes with numbers.
6. Never mark an unverified outcome as "completed"; if unsure, state "status uncertain".

When done, ask whether the user wants to copy the report to the clipboard; if yes, use write_clipboard.
