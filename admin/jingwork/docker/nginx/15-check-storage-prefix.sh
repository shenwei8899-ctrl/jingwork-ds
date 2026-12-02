#!/bin/sh
set -eu
LC_ALL=C
export LC_ALL

prefix=${MINIO_BUCKET_PREFIX:-}
case "$prefix" in
    ''|*[!a-z0-9-]*|-*|*-)
        echo 'MINIO_BUCKET_PREFIX is required and must be a valid MinIO bucket prefix' >&2
        exit 1
        ;;
esac
if [ "${#prefix}" -gt 40 ]; then
    echo 'MINIO_BUCKET_PREFIX must not exceed 40 characters' >&2
    exit 1
fi

MINIO_PUBLIC_BUCKET=${MINIO_PUBLIC_BUCKET-${prefix}-public}
case "$MINIO_PUBLIC_BUCKET" in
    ''|*[!a-z0-9-]*|-*|*-)
        echo 'MINIO_PUBLIC_BUCKET must be a valid physical bucket name' >&2
        exit 1
        ;;
esac
if [ "${#MINIO_PUBLIC_BUCKET}" -lt 3 ] || [ "${#MINIO_PUBLIC_BUCKET}" -gt 63 ]; then
    echo 'MINIO_PUBLIC_BUCKET must have 3 to 63 characters' >&2
    exit 1
fi
export MINIO_PUBLIC_BUCKET
