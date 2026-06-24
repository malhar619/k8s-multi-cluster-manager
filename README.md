# Kubernetes Multi-Cluster Management Tool

A terminal-based Python CLI for managing multiple Kubernetes clusters from a single interface.

## Features

- Multi-cluster management using separate kubeconfig files
- Namespace-based operations
- Pod management (logs, exec, describe, delete, top)
- Deployment management (describe, rollout history, restart, edit)
- StatefulSet management
- DaemonSet management
- Service management
- ConfigMap management
- Secret management (including decoded view)
- HPA management
- Node management
- Namespace shell
- Auto-refresh pod monitoring
- Cluster-to-cluster comparison
- Audit logging
- Production safety confirmation prompts
- Report generation

---

## Prerequisites

- Python 3.8+
- kubectl installed and available in PATH
- Access to one or more Kubernetes clusters
- Valid kubeconfig files

Verify:

```bash
python --version
kubectl version --client
```

---

## Installation

Clone the repository:

```bash
git clone <your-repository-url>
cd <repository-folder>
```

Run:

```bash
python k8s_cluster_manager.py
```

No external Python packages are required.

---

## Configuration

Open:

```python
CLUSTERS = {
    "1": {
        "name": "Cluster 1 - Prod",
        "env": "prod",
        "kubeconfig": r"/path/to/your/cluster1-prod.yaml"
    }
}
```

Replace:

```text
/path/to/your/cluster1-prod.yaml
```

with the actual path of your kubeconfig file.

Example:

Windows:

```python
"kubeconfig": r"C:\Users\username\.kube\config"
```

Linux:

```python
"kubeconfig": "/home/user/.kube/config"
```

Mac:

```python
"kubeconfig": "/Users/user/.kube/config"
```

You can add as many clusters as required.

---

## Getting a Kubeconfig File

### Amazon EKS

Install AWS CLI and configure credentials.

```bash
aws eks update-kubeconfig \
    --region <region> \
    --name <cluster-name>
```

Default location:

```text
~/.kube/config
```

---

### Azure AKS

Install Azure CLI and login.

```bash
az login

az aks get-credentials \
    --resource-group <resource-group> \
    --name <cluster-name>
```

Default location:

```text
~/.kube/config
```

---

### Google GKE

Install Google Cloud CLI.

```bash
gcloud auth login

gcloud container clusters get-credentials \
    <cluster-name> \
    --region <region>
```

Default location:

```text
~/.kube/config
```

---

### VMware Tanzu / TKG

Export the kubeconfig from your platform team or management cluster.

Example:

```bash
kubectl config view --raw
```

or

```bash
tanzu cluster kubeconfig get <cluster-name> --admin
```

Save the generated kubeconfig and use its path in the CLUSTERS section.

---

### OpenShift

```bash
oc login <api-server>
```

Kubeconfig is typically stored in:

```text
~/.kube/config
```

---

### Rancher

Open the Rancher UI.

Cluster → Kubeconfig File → Download

Use the downloaded file path in the configuration.

---

### On-Prem Kubernetes

Request kubeconfig access from the Kubernetes platform administrator.

---

## Reports

Generated files are saved automatically under:

```text
reports/
```

Examples:

- Log exports
- Secret exports
- Cluster comparison reports
- Audit logs

---

## Security Notes

- Never commit real kubeconfig files.
- Never commit secrets.
- Add the following to `.gitignore`:

```gitignore
reports/
*.yaml
*.yml
.kube/
```

---

## Example Workflow

1. Configure cluster kubeconfig paths.
2. Start the application.
3. Select a cluster.
4. Select a namespace.
5. Manage workloads.
6. Generate comparison reports.
7. Export logs when troubleshooting.

---

## Disclaimer

This tool can perform operational actions such as restart, edit, delete, and exec operations.

Always verify the selected cluster before executing production changes.

Production clusters require additional confirmation prompts for safety.
