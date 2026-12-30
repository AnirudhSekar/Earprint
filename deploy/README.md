# Earprint hosting

[Public browser preview](https://earprint-gules.vercel.app) runs without a backend.
Select one 1–40 second reference, then upload or record a 1–15 second excerpt.
Files must be supported by the browser and under 8 MiB. The tab holds reference
fingerprints and recent results in memory. Reloading clears both. The demo
generates a reproducible noise signal. The single-reference matcher uses a
simplified voting threshold without adaptive passes. Its results are independent
of the Python catalog benchmarks.

## Static deployment

Run `npm --prefix web ci` and `npm --prefix web run build:hosted`.
Serve only `web/dist`. For a Vercel Git integration choose web as the root
directory and use web/vercel.json. The initial deployment was a static upload.
To update manually, copy dist to a clean directory and link that directory to
the existing earprint project with Vercel CLI before running `vercel deploy --prod`.
Leave VITE_API_ORIGIN unset for browser-only matching. No AWS account is required.
The normal `npm --prefix web run build` still targets the local Python service.

## Optional private backend lab

Build from the repository root. Stage a standalone compact SQLite database
without an active WAL in an otherwise empty directory. Make it readable by UID
10001. No music archive is needed. Without the archive, matches use track paths.

```sh
docker build -t earprint:preview .
docker run --rm -p 127.0.0.1:8080:8000 \
  -e EARPRINT_WEB_ORIGIN=https://earprint-gules.vercel.app \
  --mount "type=bind,src=$PWD/data/medium.sqlite3,dst=/app/data/medium.sqlite3,readonly" \
  earprint:preview
curl http://127.0.0.1:8080/health
```

The read-only mount rebuilds the in-memory lookup at startup. Allow enough RAM
for index construction. Inspect startup memory before selecting task sizes.

* Kubernetes or EKS: load the image into the cluster or replace its name with a registry URI.
  Supply an existing earprint-index PVC with medium.sqlite3 at its root. The example
  manifest creates a private ClusterIP service. Use kubectl port-forward service/earprint
  8080:8000 for a lab.
* ECS: publish a Linux image matching the task architecture to ECR. Mount the same
  database at /app/data/medium.sqlite3 via an existing read-only volume, set
  EARPRINT_WEB_ORIGIN, expose TCP 8000 privately and check GET /health.
  Pick one orchestrator per lab. Neither is required for the public preview.

For remote recognition, first add authentication, abuse controls and HTTPS at
the gateway. CORS alone cannot prevent direct API calls. Allow only the production
frontend origin. Configure VITE_API_ORIGIN to the HTTPS gateway origin and rebuild
the hosted app. It posts audio directly to that backend. Only /recognize and
/health are exposed in container mode. History remains in the browser tab.
Revert to static mode by removing VITE_API_ORIGIN and rebuilding before deleting
the lab resources. No AWS infrastructure is provisioned by building the image.
