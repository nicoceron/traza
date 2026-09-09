# Pegasus resource policy

The user authorizes using Pegasus's available RAM, CPU and SSD for CPDI when
needed. The former 512 MiB / half-CPU source-worker profile is not a product or
hardware requirement. Do not restart healthy acquisition merely to enforce that
small profile, and do not ask again for ordinary resource increases within this
machine's available capacity.

Start the next RUES worker at 2 CPUs and 2 GiB RAM. On September 8, the live node
reported four CPUs, about 7.16 GiB allocatable RAM and about 262 GiB free on the
data filesystem. Keep enough operating capacity for Kubernetes and the running
API/Dagster services; recheck actual usage before increasing further. These are
shared resources, not a reason to reserve the whole node for an idle job.

Storage lives on Pegasus. Use the SSD as needed for bounded ingestion, indexes
and temporary joins. Preserve accepted datasets and failed-attempt evidence;
capacity authorization is not an instruction to erase existing data. Storage
and source-response caps may be raised when evidence warrants it, but source
validation, privacy, rate limits and complete-generation checks still apply.

Kubernetes supports container resource changes through the documented Pod
`resize` subresource. Check effective container resources and unchanged
container identity afterward: an accepted API patch alone does not establish
that a running process received more resources. Do not recreate a healthy Pod
and lose its non-resumable work just to resize it.

Reference: https://v1-36.docs.kubernetes.io/docs/tasks/configure-pod-container/resize-container-resources/
