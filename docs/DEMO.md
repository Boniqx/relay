# Recording Relay

Aim for 60–75 seconds. Use a fresh synthetic dataset and start after signing in. Keep the terminal, passphrase, cookies and personal browser tabs out of the capture. A screen recording is separate from the stills saved in this package.

## Prepare

Open the loopback desk from the [launch instructions](../README.md) in a clean browser profile. Use 1440 × 980 at 100% zoom. Open **AM** to check that the profile says **Rule-based simulation** and **Single process**. Preserve the map attribution. Use the date picker to select the original service day if needed.

## Shot list

| Seconds | Action | What to show |
| --- | --- | --- |
| 0–10 | Open Dispatch and select Urgent in Filters. Clear the filter. | The technician, time, customer and stock for AC compressor repair at Juniper House. |
| 10–23 | Select **#1041**, choose **Plan dispatch** and expand **Tool trace**. | Two data reads and a proposal. The status is awaiting approval. Stock would fall from 12 to 11. |
| 23–35 | Close the dialog. Reload, choose **Review plan**, then **Approve & apply**. | A pending run survives reload. The applied trace shows one issued part and one job moving to In progress. |
| 35–49 | Open **#1044**, choose **Plan dispatch**. | The thermostat relay is out of stock. The attempt fails. Choose **Edit stock**, enter 3 and save. |
| 49–62 | Choose **Retry planning**, then **Reject plan**. Inspect **Planner runs**. | Attempt 2 retains the initial failure. Rejection leaves the restocked quantity at 3. |
| 62–75 | Switch to a 390 × 844 phone viewport. Select a job, return to the list and open Parts. | The phone layout and updated quantities. |

For a longer version, create a fictional site, a unique SKU and a linked visit before recording the approval. Show that deleting a referenced part is blocked. Delete the temporary visit before deleting its part or customer.

## Short narration

> Relay is a field-service desk for a fictional team. I can filter today’s jobs, see who’s assigned and check the part a visit needs. The rule-based planner reads the job and inventory. It proposes issuing one capacitor, then waits for my approval. I can close the plan and come back to the same review. Once I approve, the job starts and the stock count drops by one. SQLite keeps both changes and the history together. A single-process lock coordinates requests for each part. Here, an empty shelf stops a second job. I can correct the count, retry and reject the new proposal. The trace keeps both attempts. Everything you see uses synthetic data.

Do not claim model inference, optimized routing, technician notifications, live customer data, measured savings or an AWS deployment.
