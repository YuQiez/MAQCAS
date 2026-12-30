FROM php:8.3-cli-alpine

RUN apk add --no-cache git unzip libzip-dev libxml2-dev oniguruma-dev \
    && docker-php-ext-install mbstring xml dom zip \
    && printf "upload_max_filesize=32M\npost_max_size=36M\nmemory_limit=256M\n" > /usr/local/etc/php/conf.d/99-uploads.ini

COPY --from=composer:2 /usr/bin/composer /usr/bin/composer

WORKDIR /var/www/html

COPY composer.json composer.lock* ./
RUN composer install --no-dev --no-interaction --prefer-dist --no-scripts

COPY . .
RUN mkdir -p storage/framework/cache/data storage/framework/sessions storage/framework/views bootstrap/cache \
    && chmod -R 775 storage bootstrap/cache

EXPOSE 8080

CMD ["php", "artisan", "serve", "--host=0.0.0.0", "--port=8080"]
