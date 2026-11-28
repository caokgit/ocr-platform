{{/* What the Ultralytics steps share (docs/specs/serving.md#the-job): the environment and the code mounts.
     serving.env takes (list $ <the S3 Secret's name>). */}}
{{- define "serving.env" -}}
{{- $v := (index . 0).Values -}}
- {name: MLFLOW_TRACKING_URI, value: {{ $v.mlflowUri | quote }}}
- {name: S3_ENDPOINT, value: {{ $v.s3Endpoint | quote }}}
- name: AWS_ACCESS_KEY_ID
  valueFrom: {secretKeyRef: {name: {{ index . 1 }}, key: AWS_ACCESS_KEY_ID}}
- name: AWS_SECRET_ACCESS_KEY
  valueFrom: {secretKeyRef: {name: {{ index . 1 }}, key: AWS_SECRET_ACCESS_KEY}}
- {name: LAB_GIT_COMMIT, value: {{ $v.gitCommit | quote }}}
- {name: ARGO_WORKFLOW, value: "{{`{{workflow.name}}`}}"}
- {name: DATASET, value: "{{`{{workflow.parameters.dataset}}`}}"}
- {name: REPOSITORY_PREFIX, value: {{ $v.repositoryPrefix | quote }}}
- {name: WORK, value: /work}
- {name: SHARED, value: /shared}
- {name: HOME, value: /work}
- {name: YOLO_CONFIG_DIR, value: /work/cfg}
- {name: YOLO_AUTOINSTALL, value: "false"}
- {name: MPLCONFIGDIR, value: /work/mpl}
- {name: PYTHONPATH, value: "/work/deps:/code:/detector"}
- {name: PYTHONUNBUFFERED, value: "1"}
{{- end -}}
{{- define "serving.mounts" -}}
- {name: work, mountPath: /work}
- {name: shm, mountPath: /dev/shm}
- {name: code, mountPath: /code}
- {name: detector, mountPath: /detector}
- {name: shared, mountPath: /shared}
{{- end -}}
{{- define "serving.volumes" -}}
- {name: work, emptyDir: {sizeLimit: 8Gi}}
- {name: shm, emptyDir: {medium: Memory, sizeLimit: 1Gi}}
- {name: code, configMap: {name: serving-code}}
- {name: detector, configMap: {name: detector-code}}   # the 2b gate's scorer (gate.py, labio.py), one scorer for both
{{- end -}}
{{/* Install a hashed lock into /work/deps (2b's pattern), then run a script; arg: (list lockfile script args) */}}
{{- define "serving.run" -}}
- bash
- -c
- |
  set -euo pipefail
  python -m pip install --quiet --disable-pip-version-check --no-deps --require-hashes --target /work/deps -r /code/{{ index . 0 }}
  exec python /code/{{ index . 1 }} {{ index . 2 }}
{{- end -}}

{{/* One workflow volume the steps share, removed with the workflow. */}}
{{- define "serving.claim" }}
  volumeClaimTemplates:
    - metadata: {name: shared}
      spec:
        accessModes: [ReadWriteOnce]
        storageClassName: local-path
        resources: {requests: {storage: 4Gi}}
  volumeClaimGC: {strategy: OnWorkflowCompletion}
{{- end }}
