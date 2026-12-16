# Shared by http.conf and https.conf.

client_max_body_size 1100m;   # video uploads (MEDIA_MAX_UPLOAD_MB defaults to 1024)

# Compress text on the way out. The app's script is ~500 KB and a course's data ~50 KB;
# a far-away visitor waits for every round trip those take, so compressed they arrive in a
# quarter of the time. Videos and images are already compressed and are left alone.
gzip on;
gzip_comp_level 5;
gzip_min_length 512;
gzip_vary on;
gzip_proxied any;   # also what Django sends through the proxy
gzip_types text/plain text/css text/javascript application/javascript application/json
           image/svg+xml application/xml font/ttf;

# The API, Django Admin and the health check go to Django.
location ~ ^/(api|django-admin|healthz)(/|$) {
    proxy_pass http://web:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    # The visitor's address as nginx saw it (replaces anything the browser sent). Django
    # uses it for lockouts, the Sign-ins page and the audit log.
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-Proto $forwarded_proto;
    proxy_read_timeout 120s;
    proxy_request_buffering off;   # stream big uploads instead of buffering them twice
}

# Debug Lab (optional container, see DEPLOY.md). The name is resolved per request, so nginx
# still starts when Debug Lab isn't running; the path then answers 502. The /debug-lab prefix
# is stripped and passed on in X-Forwarded-Prefix, which the app uses to build its links.
location = /debug-lab { return 301 /debug-lab/; }
location /debug-lab/ {
    resolver 127.0.0.11 valid=30s ipv6=off;   # Docker's internal DNS
    set $debug_lab debug-lab:8090;
    rewrite ^/debug-lab/(.*)$ /$1 break;
    proxy_pass http://$debug_lab;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $forwarded_proto;
    proxy_set_header X-Forwarded-Host $http_host;
    proxy_set_header X-Forwarded-Prefix /debug-lab;
    proxy_redirect off;
    client_max_body_size 45m;   # screenshot uploads (Debug Lab's MAX_UPLOAD_MB is 40)
    proxy_read_timeout 120s;
}

# Django Admin's CSS and JS (collected by the web container).
location /static/ {
    alias /var/static/;
    expires 7d;
}

# Videos and attachments: Django checks who may see a file, then hands it to nginx
# with X-Accel-Redirect. Never reachable directly from outside.
location /protected-media/ {
    internal;
    alias /var/media/;
}

# The built React app. Hashed assets cache for a long time; everything else falls back
# to index.html so client-side routes (/progress, /admin/...) work on refresh.
location /assets/ {
    root /usr/share/nginx/html;
    expires 1y;
    add_header Cache-Control "public, immutable";
}

location / {
    root /usr/share/nginx/html;
    try_files $uri /index.html;
    add_header Cache-Control "no-cache";
}
