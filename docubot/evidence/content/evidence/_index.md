---
title: "Microsoft Azure Data Explorer v2: evidence"
weight: 1
---

The Data Explorer connector runs KQL queries against a cluster. The query triage
playbook ran its hunt query and returned no rows in its window, so the no-hits
branch is the recorded outcome.

The connector's Configurations tab with the ADX Lab socdb configuration selected.

<!-- step: ev01-01-configuration -->
![adx-01-configuration](adx-01-configuration.png?height=600px)

The ADX Query Triage run, FINISHED, from the executed logs.

<!-- step: ev01-04-usecase-run -->
![adx-04-usecase-run](adx-04-usecase-run.png?height=600px)

The OUTPUT pane of the Run Query step, the response the cluster returned.

<!-- step: ev01-05-step-output -->
![adx-05-step-output](adx-05-step-output.png?height=600px)
