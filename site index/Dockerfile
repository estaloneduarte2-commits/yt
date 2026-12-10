FROM php:8.3-apache

COPY . /var/www/html/

RUN a2enmod rewrite headers setenvif && \
    printf '<Directory /var/www/html>\n    CGIPassAuth On\n</Directory>\nSetEnvIf Authorization "(.*)" HTTP_AUTHORIZATION=$1\n' > /etc/apache2/conf-enabled/auth-pass.conf

EXPOSE 80

CMD ["sh", "-c", "sed -i \"s/Listen 80/Listen ${PORT:-80}/g\" /etc/apache2/ports.conf && sed -i \"s/:80/:${PORT:-80}/g\" /etc/apache2/sites-available/000-default.conf && apache2-foreground"]
