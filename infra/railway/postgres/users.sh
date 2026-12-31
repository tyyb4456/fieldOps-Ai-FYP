#!/bin/sh
# Only at the first start, with an empty volume. The same users as on a server.
set -eu
{
    printf "\\set owner_password '%s'\n" "$OWNER_PASSWORD"
    printf "\\set app_password '%s'\n" "$APP_PASSWORD"
    printf "\\set backup_password '%s'\n" "$BACKUP_PASSWORD"
    cat /usr/share/fieldops/users.sql
    # From now on the superuser can sign in only inside of this container.
    echo "ALTER ROLE postgres PASSWORD NULL;"
} | psql -v ON_ERROR_STOP=1 -q -U postgres -d postgres -f -
