# fttune's page as served from the web (https://tuner.thums.com.br): the very files fttune serves itself, with
# index.html naming where the fttune each visitor runs on their own computer answers (core.js reads it).
# Built from the repository's root: docker build -f tuner/deploy/Dockerfile .
FROM nginx:stable-alpine
COPY tuner/deploy/nginx.conf /etc/nginx/conf.d/default.conf
RUN rm -rf /usr/share/nginx/html/*
COPY tuner/fttune/web/ /usr/share/nginx/html/
RUN sed -i 's|<meta charset="utf-8">|& <meta name="fttune-backend" content="http://127.0.0.1:8765">|' \
        /usr/share/nginx/html/index.html \
 && grep -q 'name="fttune-backend"' /usr/share/nginx/html/index.html
