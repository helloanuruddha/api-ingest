{{/* Chart name, truncated to the 63-character DNS label limit. */}}
{{- define "api-ingest.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/* Fully qualified app name: release name plus chart name, unless the release already contains it. */}}
{{- define "api-ingest.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{- define "api-ingest.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "api-ingest.selectorLabels" -}}
app.kubernetes.io/name: {{ include "api-ingest.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "api-ingest.labels" -}}
helm.sh/chart: {{ include "api-ingest.chart" . }}
{{ include "api-ingest.selectorLabels" . }}
app.kubernetes.io/version: {{ include "api-ingest.imageTag" . | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: api-ingest
{{- end }}

{{- define "api-ingest.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "api-ingest.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{- define "api-ingest.imageTag" -}}
{{- .Values.image.tag | default .Chart.AppVersion }}
{{- end }}

{{- define "api-ingest.redisName" -}}
{{- printf "%s-redis" (include "api-ingest.fullname" .) | trunc 63 | trimSuffix "-" }}
{{- end }}
