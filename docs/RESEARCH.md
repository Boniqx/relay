# What a dispatcher needs before a visit

A technician is due at a customer site. The desk has one replacement part left and two open jobs that need it. Which job should get it? Relay focuses on the decision before anyone promises that part to a technician.

## Evidence and design choices

**Find the right job.** Jobber groups customer work in a searchable list and lets dispatchers narrow it by status. [Jobber, Jobs list page and key metrics](https://help.getjobber.com/en/articles/jobs-list-page-and-key-metrics/). In Relay, a dispatcher can filter jobs and inspect one customer's work without asking the planner to search for it.

**Keep the service context attached.** Dynamics 365 links a work order to a service account and tracks priority and progress. A technician's booking is a separate scheduling concept. [Microsoft, Work order architecture](https://learn.microsoft.com/en-us/dynamics365/field-service/field-service-architecture). Relay links each job to a customer and deliberately omits a full booking engine. A job's status alone cannot establish that a technician is free.

**Check quantities before changing stock.** Salesforce separates items required for a job from items actually consumed during service. [Salesforce, Set up your field service inventory](https://help.salesforce.com/s/articleView?id=service.fs_set_up_parts.htm&language=en_US&type=5). Relay uses that distinction to keep planning separate from inventory changes. A proposal is no evidence that a part was picked, installed or billed.

**Give the dispatcher the last word.** Microsoft's preview documentation describes preparing a change plan without updating work orders or parts, then confirming changes. [Microsoft, Field Service capabilities in Service Agent](https://learn.microsoft.com/en-us/dynamics365/field-service/service-agent-overview). Relay saves a run and its tool history so the owner can review the proposal before committing it. The business question on approval is whether the plan still fits current stock and job data.

## Scope of the evidence

These public product guides, consulted 26 December 2026, document examples of field-service workflows. Relay's approval rule, simplified inventory and fictional example above are design choices. No customer interviews or measured savings underpin the demo. All records are synthetic. The app has no connection to the products cited here.
