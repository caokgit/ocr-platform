{{/* What the gate's steps share (docs/specs/serving.md#the-gold-set-gate): the environment and the mounts. */}}
{{- define "rerank.env" -}}
- {name: MLFLOW_TRACKING_URI, value: {{ .Values.mlflowUri | quote }}}
- {name: S3_ENDPOINT, value: {{ .Values.s3Endpoint | quote }}}
- name: AWS_ACCESS_KEY_ID
  valueFrom: {secretKeyRef: {name: {{ .Values.s3Secret }}, key: AWS_ACCESS_KEY_ID}}
- name: AWS_SECRET_ACCESS_KEY
  valueFrom: {secretKeyRef: {name: {{ .Values.s3Secret }}, key: AWS_SECRET_ACCESS_KEY}}
- {name: LAB_GIT_COMMIT, value: {{ .Values.gitCommit | quote }}}
- {name: ARGO_WORKFLOW, value: "{{`{{workflow.name}}`}}"}
- {name: WORK, value: /work}
- {name: HOME, value: /work}
- {name: YOLO_CONFIG_DIR, value: /work/cfg}
- {name: MPLCONFIGDIR, value: /work/mpl}
- {name: PYTHONPATH, value: /work/deps}
- {name: PYTHONUNBUFFERED, value: "1"}
{{- end -}}
{{- define "rerank.mounts" -}}
- {name: work, mountPath: /work}
- {name: code, mountPath: /code}
- {name: prompts, mountPath: /prompts}
- {name: shared, mountPath: /shared}
{{- end -}}
