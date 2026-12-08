# Imagen de la UI: nginx sin privilegios (uid 101, puerto 8080) que sirve los estáticos y
# reenvía /api/ y /monitor/ a los Services del clúster.
#   docker build -t wine-ui:local ui
FROM nginxinc/nginx-unprivileged:1.29.8-alpine

# El entrypoint exporta NGINX_LOCAL_RESOLVERS con el DNS de /etc/resolv.conf (el del
# clúster) y genera /etc/nginx/conf.d/default.conf a partir de la plantilla.
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1

COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY static/ /usr/share/nginx/html/

EXPOSE 8080
