#!/bin/bash
set -euo pipefail
dev=/dev/tsuzero
size=$((16 * 1024 * 1024))

fail() { echo "Ошибка: $*" >&2; exit 1; }
[[ $EUID == 0 ]] || fail "запусти sudo bash test.sh"
[[ -b "$dev" && ! -L "$dev" && -d /sys/block/tsuzero ]] || fail "не найден диск $dev"
[[ $(blockdev --getsize64 "$dev") == "$size" ]] || fail "ожидался размер 16 МиБ"
[[ $(blockdev --getro "$dev") == 1 ]] || fail "не установлен режим только для чтения"
echo "Диск размером 16 МиБ доступен только для чтения."

cmp -n "$size" "$dev" /dev/zero
echo "Все $size байт равны нулю."

if msg=$(LC_ALL=C dd if=/dev/zero of="$dev" bs=512 count=1 oflag=direct conv=nocreat,notrunc 2>&1); then
    fail "диск принял запись"
fi
case "$msg" in
    *"Permission denied"*|*"Read-only file system"*|*"Operation not permitted"*)
        echo "Запись отклонена. Все проверки пройдены." ;;
    *) fail "не удалось подтвердить запрет записи — $msg" ;;
esac
