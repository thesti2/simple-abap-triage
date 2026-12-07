# Future Design / Consideration

1. Traceability / Tracker: 
	option 1: Web app frontend to track the ticket history 
	option 2: integrate with ticketing system (Jira/SNow) for ticket tracker
2. ADT from hosted MCP (HTTP) instead of stdio and hosted internally → spec: docs/features/adt-cloud-run.md (draft)
3. Accountability: Which user ID to be used by Agent to do changes in SAP? How authentication can be done based on the action approver? → spec: docs/features/adt-cloud-run.md (principal propagation)
4. Email integration to send to ticket creator (if integrated with ticketing system), requesting for user acceptance test.