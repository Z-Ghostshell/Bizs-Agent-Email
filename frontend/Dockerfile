FROM node:20-alpine AS build

ARG ENVIRONMENT=local

WORKDIR /app

COPY package*.json ./
RUN npm ci --silent

COPY . .

RUN if [ "$ENVIRONMENT" = "development" ]; then \
      npm run build-dev; \
    elif [ "$ENVIRONMENT" = "local" ]; then \
      npm run build-local; \
    else \
      npm run build; \
    fi

FROM nginx:1.30.1-alpine AS production

RUN apk add --no-cache curl

COPY --from=build /app/dist /usr/share/nginx/html
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD curl -f http://localhost/health || exit 1

CMD ["nginx", "-g", "daemon off;"]
