#!/usr/bin/env python3
"""Regenerate streamhub/locales/ru.json.

Keys are the English strings exactly as they appear in the code, so this script imports them
instead of copying them by hand where possible (the help text, mode hints, …).
Run it from the repository root:  python3 tools/make_ru_locale.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from streamhub.config import MODE_HINT  # noqa: E402
from streamhub.maintenance import KIND_LABEL  # noqa: E402
from streamhub.ui.app import STATE_LABELS  # noqa: E402
from streamhub.ui.help import HELP  # noqa: E402

HELP_RU = """[b]Клавиши[/b]
  [b]p[/b]  новый поток из буфера обмена (скопировал ссылку → нажал p)
  [b]n[/b]  новый поток (диалог + избранное)        [b]a[/b]  добавить ссылки в поток
  [b]f[/b]  ★ избранное (быстрый старт / правка)    [b]b[/b]  ★ сохранить текущее
  [b]i[/b]  очередь: порядок, удаление, переход к любому элементу
  [b]s[/b]  старт / стоп         [b]Shift+S[/b]  старт / стоп всех потоков
  [b]r[/b]  перезапустить текущий элемент (получить свежие ссылки)
  [b]>[/b]  следующий            [b]<[/b]  предыдущий      [b][[/b] / []][/b]  перемотка ∓60 с
  [b]R[/b]  запись на диск (продолжается, даже когда никто не смотрит)
  [b]t[/b]  субтитры прямо в картинке               [b]w[/b]  повтор очереди
  [b]v[/b]  качество 240p…1080p30 [b]m[/b]  режим copy / x264 / x264+ / только звук
  [b]e[/b]  переименовать поток  [b]d[/b]  удалить поток
  [b]k[/b]  отключить выбранный хост  [b]Shift+K[/b]  отключить все хосты потока
  [b]c[/b]  скопировать команду mpv   [b]y[/b] (или [b]ПКМ по журналу[/b]) скопировать лог
  [b]ПКМ по потоку[/b] — меню копирования (адрес, источник, mpv, плейлист, страница)
  [b]o[/b]  настройки (config.json прямо здесь)     [b]x[/b]  сброс настроек
  [b]u[/b]  компоненты: версии, обновление yt-dlp / textual, проверка YouTube
  [b]l[/b]  размер журнала        [b]Q[/b]  выход

[b]Один порт, несколько путей[/b]
  • Все потоки живут на одном порту (по умолчанию 8888). Если он занят — берётся следующий.
    [b]http://IP:8888/1[/b] — поток №1, [b]/2[/b] — поток №2 и так далее.
  • [b]http://IP:8888/[/b] — страница со всеми потоками (работает и с телефона, обновляется сама).
    Кнопка [b]Смотреть здесь[/b] играет поток прямо в браузере. Если задан [b]api_token[/b], страница
    становится пультом: очередь, перемотка, качество, субтитры, запись.
  • [b]http://IP:8888/playlist.m3u[/b] — все потоки, [b]/1.m3u[/b] — один
    (двойной клик по такому файлу открывает его в VLC / MPC-HC).
  • [b]http://IP:8888/status[/b] и [b]/1/status[/b] — JSON. [b]/metrics[/b] — Prometheus.
  • Поток, остановленный клавишей [b]s[/b], или закончивший очередь, сам от плеера не поднимется,
    пока не нажмёшь [b]s[/b] снова.

[b]Режимы[/b]
  [b]copy[/b]   — без перекодирования, если формат подходит (почти нулевая нагрузка на сервер).
  [b]x264[/b]   — перекодирование под быстрое декодирование: для старых плееров и слабого канала.
  [b]x264+[/b]  — то же, но кадр фиксированного размера: окно плеера не слетает между видео.
  [b]звук[/b]   — только аудио: радио, подкасты, музыкальные эфиры.

[b]Субтитры[/b]
  [b]t[/b] переключает языки: субтитры YouTube (при необходимости с автопереводом), файл .srt / .ass
  рядом с фильмом или дорожка внутри .mkv. Текст становится частью картинки, поэтому его покажет
  любой плеер; цена — перекодирование. Языки: [b]subtitle_languages[/b], например ru,en.

[b]Локальные файлы[/b]
  Вместо ссылки можно вставить путь. Папка превращается в очередь из всех видео и музыки в ней.

[b]Запись[/b]
  [b]R[/b] пишет тот же готовый поток в файл, пока его смотрят (один ffmpeg, два выхода).
  Запись удерживает поток живым даже без зрителей — можно включить и уйти. Файлы кладутся
  в папку [b]record_dir[/b]; после перезапуска или повтора начинается новая часть.

[b]Когда YouTube ругается[/b]
  «[b]Подтвердите, что вы не робот[/b]» приходит от YouTube, а не от yt-dlp: запрос показался
  ему автоматическим. StreamHub борется с этим сам, но порядок лечения такой:
  [b]1.[/b] Свежий yt-dlp. Пакеты дистрибутивов отстают на недели, а YouTube меняется постоянно.
     [b]u[/b] → [b]«Своя копия»[/b]: StreamHub поставит свежий yt-dlp себе в venv (без sudo)
     и дальше будет брать его. Автообновление — [b]ytdlp_auto_update[/b].
  [b]2.[/b] JS-рантайм. [b]Своя копия[/b] ставит его сама. Подойдёт и свой: node 22 и новее или
     deno 2.3 и новее. Без него бывает "Requested format is not available".
  [b]3.[/b] Меньше запросов. Ссылки берутся только когда плеер реально подключился, между
     вызовами выдерживается пауза ([b]ytdlp_min_interval[/b]), после отказа — выдержка
     ([b]botcheck_cooldown[/b]). Обходные наборы ([b]ytdlp_retry_args[/b]) перебираются сами,
     сработавший запоминается.
  [b]4.[/b] Куки. Настройки ([b]o[/b]) → [b]cookies_from_browser = firefox[/b] (или chromium),
     либо [b]cookies_file[/b] с cookies.txt. Бери [b]запасной аккаунт[/b] и экспортируй из
     приватного окна, которое потом закрываешь: куки активной сессии YouTube перевыпускает.
  [b]5.[/b] IPv4. [b]force_ipv4[/b] включён по умолчанию, с IPv6 проверка срабатывает чаще.
  Проверить, помогло ли: [b]u[/b] → [b]«Проверить YouTube»[/b].

[b]Плееры на очень старом железе[/b]
  [b]1) MPC-HC (Windows 7):[/b]
    • Рендерер (Вид → Настройки → Воспроизведение → Вывод): [b]Overlay Mixer[/b] (самый лёгкий)
      или обычный [b]EVR[/b] без Custom Presenter. Для EVR Custom — масштабирование
      [b]Bilinear[/b], буферов 3–4.
    • Внутренний видеодекодер: потоков декодирования — [b]2[/b].
    • Звук: рендерер [b]System Default[/b] / DirectSound, включи [b]Auto A/V Sync correction[/b],
      выключи [b]Normalize[/b] в Audio Switcher.
  [b]2) VLC (старые Linux и Windows):[/b]
    • Видео → Вывод: [b]XVideo output (XCB)[/b] в Linux, включи [b]Accelerated video output[/b],
      [b]Deinterlacing[/b] → [b]Off[/b].
    • Звук → модуль вывода: [b]ALSA[/b] в Linux (DirectX в Windows). Выключи
      [b]Time-Stretching[/b] и [b]Dolby Surround[/b] — из-за них рассинхрон на старте.
    • Кодеки: [b]Skip H.264 in-loop deblocking filter[/b] → [b]All[/b] (или Non-ref):
      до 30% нагрузки с Atom на 480p.
  [b]3) mpv:[/b] нажми [b]c[/b] — в буфер ляжет готовая команда с разумным кэшем.

Esc / Enter — закрыть справку"""

STRINGS = {
    "Subtitles: {value} — applies on the next start (r for now)":
        "Субтитры: {value} — со следующего запуска (r — сейчас)",
    "off": "выкл",
    "The queue will start over when it ends": "Очередь начнётся заново, когда закончится",
    "Repeat is off": "Повтор выключен",
    "queue repeats ([b]w[/b])": "очередь повторяется ([b]w[/b])",
    "subtitles: {code} ([b]t[/b])": "субтитры: {code} ([b]t[/b])",
    " … {n} before": " … выше ещё {n}",
    "Shuffle (h)": "Перемешать (h)",
    "  [red]— YouTube needs one: press o, 'Own copy' brings it[/red]":
        "  [red]— нужна для YouTube: нажми o, «Своя копия» поставит её[/red]",
    "  [red]— too old for yt-dlp: press o, 'Own copy' brings a newer one[/red]":
        "  [red]— слишком старая для yt-dlp: нажми o, «Своя копия» поставит новую[/red]",
    # ── main window ──
    "Streams": "Потоки",
    "Players on the selected stream": "Хосты выбранного потока",
    "Selected stream": "Выбранный поток",
    "Journal — press y or right-click to copy": "Журнал — y или ПКМ, чтобы скопировать",
    "Copy journal": "Копировать журнал",
    "Copy journal (y)": "Скопировать журнал (y)",
    "measuring…": "измеряю…",
    "#": "№", "Path": "Путь", "State": "Статус", "Now playing": "Сейчас",
    "Position": "Позиция", "Qual.": "Кач.", "Mode": "Режим", "Hosts": "Хостов",
    "Out": "Исх.", "Sent": "Отдано", "Host": "Хост", "Conn": "Соед", "Uptime": "Время",
    "Rate": "Скорость", "Queue": "Очередь", "Dropped": "Сброс",
    "http://{ip}:{port} · {streams} stream(s) · {hosts} host(s)":
        "http://{ip}:{port} · потоков: {streams} · хостов: {hosts}",
    "this machine: http://{ip}:{port}/  (stream #1: /1, playlist: /playlist.m3u) · help: ?":
        "адрес этого ПК: http://{ip}:{port}/  (поток №1: /1, плейлист: /playlist.m3u) · справка: ?",
    "restored {count} stream(s)": "восстановлено потоков: {count}",
    "Stream #{id}: point your player at http://{ip}:{port}/{id}":
        "Поток №{id}: подключайся на http://{ip}:{port}/{id}",
    "internal error: {message}": "внутренняя ошибка: {message}",
    "Create a stream first (n, p or f)": "Сначала создай поток (n, p или f)",
    # ── notifications ──
    "★ saved to favourites: '{title}' ({url})": "★ сохранено в избранное: «{title}» ({url})",
    "★ In favourites: {title}": "★ В избранном: {title}",
    "★ Updated: {title}": "★ Обновлено: {title}",
    "Added to the queue: {count}": "Добавлено в очередь: {count}",
    "[#{id}] stopped by hand": "[#{id}] остановлен вручную",
    "All streams stopped": "Все потоки остановлены",
    "All streams started": "Все потоки запущены",
    "Stream #{id}: cached links dropped, restarting…":
        "Поток #{id}: кэш ссылок сброшен, перезапускаю…",
    "Seeking to {position} — restarting ffmpeg": "Перемотка на {position} — перезапускаю ffmpeg",
    "Nothing to record: the queue is empty": "Нечего записывать: очередь пуста",
    "Recording to {folder} — the stream keeps running even with no viewers":
        "Запись в {folder} — поток продолжится, даже если никто не смотрит",
    "Recording stopped": "Запись остановлена",
    "New name for stream #{id}": "Новое имя потока #{id}",
    "The queue is empty": "Очередь пуста",
    "Quality {value} — applies on the next start (r for now)":
        "Качество {value} — применится со следующего старта (r — сразу)",
    "Mode '{value}' — applies on the next start (r for now)":
        "Режим «{value}» — применится со следующего старта (r — сразу)",
    "Host {ip} disconnected": "Хост {ip} отключён",
    "Stream #{id}: every host disconnected": "Поток #{id}: все хосты отключены",
    "The journal is empty": "Журнал пуст",
    "Journal copied ({lines} lines)": "Лог скопирован ({lines} строк)",
    "mpv command copied": "Команда mpv скопирована",
    "settings saved": "настройки сохранены",
    "could not write {path}": "не смог записать {path}",
    "Settings applied. Quality, mode and port take effect on the next start":
        "Настройки применены. Качество, режим и порт — со следующего старта потока",
    "Delete {path} and recreate it with the defaults?":
        "Удалить {path} и создать заново со значениями по умолчанию?",
    "configuration reset to defaults": "конфиг пересоздан со значениями по умолчанию",
    "Settings reset": "Настройки сброшены",
    "Stream #{id} copied": "Поток #{id} скопирован",
    "Delete '{name}' ({path}) together with its queue?":
        "Удалить «{name}» ({path}) вместе с очередью?",
    "{count} stream(s) are recording. Quit anyway?":
        "Идёт запись ({count}). Всё равно выйти?",
    "Players are connected. Quit and stop every stream?":
        "Есть подключённые плееры. Выйти и остановить все потоки?",
    "No xclip / xsel / wl-paste found: sudo apt install xclip":
        "Не нашёл xclip / xsel / wl-paste: sudo apt install xclip",
    "No xclip / xsel / wl-paste found": "Не нашёл xclip / xsel / wl-paste",
    "No links in the clipboard": "В буфере обмена нет ссылок",
    "Clipboard is empty": "Буфер обмена пуст",
    # ── detail pane ──
    "[b]No streams yet.[/b]\n\nCopy a link and press [b]p[/b] (or [b]n[/b]) — the stream is "
    "created and waits for a player.\n[b]f[/b] — start from ★ favourites, [b]o[/b] — settings, "
    "[b]u[/b] — components, [b]?[/b] — help.\nWeb page: [u]http://{ip}:{port}/[/u]":
        "[b]Пока нет потоков.[/b]\n\nСкопируй ссылку и нажми [b]p[/b] (или [b]n[/b]) — поток "
        "создастся и станет ждать плеер.\n[b]f[/b] — запуск из ★ избранного, [b]o[/b] — настройки, "
        "[b]u[/b] — компоненты, [b]?[/b] — справка.\nСтраница: [u]http://{ip}:{port}/[/u]",
    "[b]{name}[/b]   [{style}]{state}[/{style}]   path [b]{path}[/b] "
    "(port {port}, {mode}, {quality})":
        "[b]{name}[/b]   [{style}]{state}[/{style}]   путь [b]{path}[/b] "
        "(порт {port}, {mode}, {quality})",
    "Player address:  [u]http://{ip}:{port}/{id}[/u]   "
    "[dim](playlist: /{id}.m3u · all: /playlist.m3u)[/dim]":
        "Адрес для плеера:  [u]http://{ip}:{port}/{id}[/u]   "
        "[dim](плейлист: /{id}.m3u · все: /playlist.m3u)[/dim]",
    "[bold red]● RECORDING[/bold red] {file} · {size}":
        "[bold red]● ИДЁТ ЗАПИСЬ[/bold red] {file} · {size}",
    "Now: [b]{title}[/b]": "Сейчас: [b]{title}[/b]",
    "live ": "эфир ",
    "live, {time} into this session": "прямой эфир, {time} с начала сеанса",
    "Output:  {info}": "Выход:  {info}",
    "ffmpeg: speed {speed} · bitrate {bitrate} · frames {frames} · fps {fps}":
        "ffmpeg: скорость {speed} · битрейт {bitrate} · кадров {frames} · fps {fps}",
    "[red]{value} — the server cannot encode fast enough[/red]":
        "[red]{value} — сервер не успевает кодировать[/red]",
    " · [red]{n} dropped[/red]": " · [red]потеряно {n}[/red]",
    "[yellow]no data for {quiet}s (restart after {limit}s)[/yellow]":
        "[yellow]данных нет {quiet} с (перезапуск после {limit} с)[/yellow]",
    "[yellow]consecutive failures: {n} of {total}[/yellow]":
        "[yellow]повторов подряд: {n} из {total}[/yellow]",
    "[yellow]What to do: [b]u[/b] — update yt-dlp (or 'Own copy'), [b]o[/b] — set "
    "cookies_from_browser: firefox[/yellow]":
        "[yellow]Что делать: [b]u[/b] — обновить yt-dlp (или «Своя копия»), [b]o[/b] — вписать "
        "cookies_from_browser: firefox[/yellow]",
    "Queue ([b]i[/b] — manager, [b]b[/b] — save current to ★):":
        "Очередь ([b]i[/b] — менеджер, [b]b[/b] — текущее в ★):",
    " … {n} more": " … ещё {n}",
    "[b]On the old machine[/b] ([b]c[/b] to copy):":
        "[b]На старой машине[/b] ([b]c[/b] — скопировать):",
    "↻ retry {n}/{total}": "↻ повтор {n}/{total}",
    # ── dialogs ──
    "New stream": "Новый поток",
    "Add to the queue of stream #{id}": "Добавить в очередь потока №{id}",
    "Paste links (YouTube, Twitch, direct URLs), file paths, or pick a favourite:":
        "Вставь ссылки (YouTube, Twitch, прямые адреса), пути к файлам или выбери из избранного:",
    "★ Favourites ": "★ Избранное ",
    "pick a saved channel or link…": "выбери сохранённый канал или ссылку…",
    "+ Insert": "+ В поле",
    "★ Save (Ctrl+B)": "★ Сохранить (Ctrl+B)",
    "Preset ": "Профиль ",
    "custom": "свой",
    " Quality ": " Качество ",
    " Mode ": " Режим ",
    "Create / add  (Ctrl+S)": "Создать / добавить  (Ctrl+S)",
    "Paste  (Ctrl+V)": "Вставить  (Ctrl+V)",
    "Cancel  (Esc)": "Отмена  (Esc)",
    "Cancel (Esc)": "Отмена (Esc)",
    "Close (Esc)": "Закрыть (Esc)",
    "OK (Enter)": "OK (Enter)",
    "Taken from the clipboard: {count}": "Подставлено из буфера обмена: {count}",
    "Added: {url}": "Добавлено: {url}",
    "There are no links in the box": "В поле ввода нет ссылок",
    "No links or file paths found": "Не нашёл ни одной ссылки или пути к файлу",
    "Saved to favourites (new: {count})": "Сохранено в избранное (новых: {count})",
    "[b]★ Favourite links and channels[/b]  (file: ~/.config/streamhub/favorites.json)":
        "[b]★ Избранные ссылки и каналы[/b]  (файл: ~/.config/streamhub/favorites.json)",
    "Title": "Название", "Link / path": "Ссылка / путь", "Add a new entry:": "Добавить запись:",
    "Title (optional)": "Название (необязательно)",
    "+ Save": "+ Сохранить", "From clipboard (p)": "Из буфера (p)",
    "▶ New stream (Enter)": "▶ Новый поток (Enter)", "+ To queue (a)": "+ В очередь (a)",
    "Rename (e)": "Переименовать (e)", "Delete (d)": "Удалить (d)",
    "Pasted: {url}": "Вставлено: {url}",
    "Enter a valid link or file path": "Укажи корректную ссылку или путь к файлу",
    "Added to favourites: {title}": "Добавлено в избранное: {title}",
    "The favourites list is empty": "Список избранного пуст",
    "Removed: {title}": "Удалено: {title}",
    "Renamed: {title}": "Переименовано: {title}",
    "New title": "Новое название",
    "[b]Queue of stream #{id} — {name}[/b]": "[b]Очередь потока #{id} — {name}[/b]",
    "Enter — play · d — remove · w / s — move · h — shuffle · b — to favourites":
        "Enter — играть · d — убрать · w / s — двигать · h — перемешать · b — в избранное",
    "Length": "Длина", "played": "сыграно", "current": "текущий", "queued": "в очереди",
    "▶ Play (Enter)": "▶ Играть (Enter)", "Remove (d)": "Удалить (d)",
    "Up (w)": "Выше (w)", "Down (s)": "Ниже (s)",
    "[b]Settings[/b]  ({path})": "[b]Настройки[/b]  ({path})",
    "Ctrl+S — save and apply · Esc — cancel. Bad values are clamped.":
        "Ctrl+S — сохранить и применить · Esc — отмена. Неверные значения зажимаются.",
    "[dim]Switches: true / false · quality: {qualities} · modes: {modes}[/dim]":
        "[dim]Галочки: true / false · качество: {qualities} · режимы: {modes}[/dim]",
    "Save (Ctrl+S)": "Сохранить (Ctrl+S)",
    "[b]Y[/b] — yes     [b]N[/b] / Esc — no": "[b]Y[/b] — да     [b]N[/b] / Esc — нет",
    # ── components ──
    "[b]Components and updates[/b]  ·  StreamHub {version}":
        "[b]Компоненты и обновления[/b]  ·  StreamHub {version}",
    "What is happening": "Что происходит",
    "[dim]Press a button — every step shows up here and in the journal.[/dim]":
        "[dim]Нажми кнопку — каждый шаг будет виден здесь и в журнале.[/dim]",
    "collecting information…": "собираю сведения…",
    "not found": "не найден", "not needed": "не требуется", "yes": "да", "no": "нет",
    "            from: {kind} · {path}": "            откуда: {kind} · {path}",
    "  [red]({days} days old — update it)[/red]":
        "  [red]({days} дн. — пора обновить)[/red]",
    "[b]Cookies[/b]     {state}": "[b]Куки[/b]        {state}",
    "browser {name}": "браузер {name}", "file {path}": "файл {path}",
    "[yellow]not configured[/yellow] — the main cure for the bot check (settings, key o)":
        "[yellow]не настроены[/yellow] — главное лекарство от бот-проверки (настройки, клавиша o)",
    "[b]IPv4 only[/b]   {flag} · {gap}s between yt-dlp calls":
        "[b]Только IPv4[/b] {flag} · пауза между вызовами yt-dlp {gap} с",
    "[b]Workaround[/b]  {args}": "[b]Обход[/b]       {args}",
    "            [yellow]distribution packages lag by weeks — 'Own copy' is the actual cure "
    "for the bot check[/yellow]":
        "            [yellow]пакеты дистрибутивов отстают на недели — «Своя копия» и есть "
        "лечение бот-проверки[/yellow]",
    "[dim]ffmpeg is a system package: sudo apt install --only-upgrade ffmpeg.[/dim]":
        "[dim]ffmpeg — системный пакет: sudo apt install --only-upgrade ffmpeg.[/dim]",
    "Update yt-dlp (u)": "Обновить yt-dlp (u)",
    "Own copy of yt-dlp (o)": "Своя копия yt-dlp (o)",
    "Test YouTube (c)": "Проверить YouTube (c)",
    "textual (t)": "textual (t)",
    "Already running, hold on": "Уже выполняется, подожди",
    "now using {path} ({version})": "теперь использую {path} ({version})",
    # ── copy menu ──
    "[b]Copy — stream #{id} ({name})[/b]  [dim](address already copied)[/dim]":
        "[b]Копирование — поток #{id} ({name})[/b]  [dim](адрес уже в буфере)[/dim]",
    "Stream address": "Адрес потока", "Source link": "Ссылка источника",
    "mpv command": "Команда mpv", "Playlist": "Плейлист", "Web page": "Страница",
    "Journal": "Журнал",
    "[6] Copy the journal (last 60 lines)": "[6] Скопировать журнал (последние 60 строк)",
}

RU_STATES = {
    "■ stopped": "■ остановлен",
    "… resolving links": "… получаю ссылки",
    "◌ waiting for a player": "◌ ждёт плеер",
    "▶ playing": "▶ идёт",
    "⏸ paused, nobody watching": "⏸ пауза, никто не смотрит",
    "⏸ paused: player not reading": "⏸ пауза: плеер не читает",
    "◌ no players": "◌ нет плееров",
    "↻ retrying": "↻ повтор",
    "✔ finished": "✔ завершён",
    "✖ error": "✖ ошибка",
}

RU_MODES = {
    "copy (no re-encoding when the source already fits)":
        "copy (без перекодирования, если формат подходит)",
    "x264 (always re-encode, tuned for fast decoding)":
        "x264 (всегда перекодировать, под быстрое декодирование)",
    "x264+ fixed frame size (player window stays put between videos)":
        "x264+ фиксированный кадр (окно плеера не слетает между видео)",
    "audio only (radio, podcasts — no video decoding at all)":
        "только звук (радио, подкасты — видео не декодируется)",
}

RU_KINDS = {
    "StreamHub's own copy": "своя копия StreamHub",
    "pipx": "pipx",
    "pip --user": "pip --user",
    "distribution package (usually weeks behind)": "пакет дистрибутива (обычно отстаёт)",
    "standalone binary": "отдельный бинарник",
}

RU_SETTINGS = {
    "HTTP port for every stream": "HTTP-порт для всех потоков",
    "Listen on address (0.0.0.0 = everywhere)": "Слушать на адресе (0.0.0.0 — все)",
    "Only allow local networks": "Пускать только локальную сеть",
    "Control API token (empty = read-only)": "Токен API управления (пусто — только чтение)",
    "Default quality": "Качество по умолчанию",
    "Default mode": "Режим по умолчанию",
    "Recordings folder": "Папка для записей",
    "Recording container (ts/mkv)": "Контейнер записи (ts/mkv)",
    "Fast-start buffer, sec": "Буфер быстрого старта, с",
    "Pause when nobody watches, sec": "Пауза, когда никто не смотрит, с",
    "Rewind on resume, sec": "Откат при возобновлении, с",
    "Per-player queue, MB": "Очередь на плеер, МБ",
    "\"Player stopped reading\" threshold, KB": "Порог «плеер не читает», КБ",
    "Per-player send buffer, KB (0 = kernel)": "Буфер отправки плееру, КБ (0 — ядро)",
    "Drop a frozen player after, sec": "Отключать замерший плеер через, с",
    "Restart silent ffmpeg after, sec": "Перезапуск молчащего ffmpeg через, с",
    "Retries per queue item": "Повторов на элемент очереди",
    "Longest pause between retries, sec": "Максимальная пауза между повторами, с",
    "Resolve this many items ahead": "Готовить вперёд элементов",
    "Expand playlists into the queue": "Раскрывать плейлисты в очередь",
    "Videos taken from one playlist": "Видео из одного плейлиста",
    "Start restored streams on launch": "Запускать восстановленные потоки",
    "Cookies from browser": "Куки из браузера",
    "cookies.txt file (instead of a browser)": "Файл cookies.txt (вместо браузера)",
    "IPv4 only for yt-dlp (-4)": "Только IPv4 для yt-dlp (-4)",
    "Minimum seconds between yt-dlp calls": "Минимум секунд между вызовами yt-dlp",
    "Pause after a bot check, sec": "Пауза после бот-проверки, с",
    "Warn when yt-dlp is older than, days": "Ругаться, если yt-dlp старше, дней",
    "Update yt-dlp on startup": "Обновлять yt-dlp при запуске",
    "x264 preset": "Пресет x264",
    "x264 quality (CRF, lower is better)": "Качество x264 (CRF, меньше — лучше)",
    "Video bitrate ceiling, kbit/s": "Потолок битрейта видео, кбит/с",
    "Audio bitrate, kbit/s": "Битрейт звука, кбит/с",
    "Interface language (auto/en/ru…)": "Язык интерфейса (auto/en/ru…)",
    "Subtitle languages (ru,en; empty = automatic)": "Языки субтитров (ru,en; пусто — авто)",
    "Subtitle size": "Размер субтитров",
    "yt-dlp command": "Команда yt-dlp",
    "ffmpeg command": "Команда ffmpeg",
    "ffprobe command": "Команда ffprobe",
}


# Short labels for the footer (they come from kb() / Binding descriptions).
RU_KEYS = {
    "Subtitles": "Субтитры", "Repeat": "Повтор", "Shuffle": "Перемешать", "+Queue": "+Очередь",
    "New": "Новый", "Clipboard": "Из буфера", "★Saved": "★Избранное", "+Save": "+В избр.",
    "+Links": "+Ссылки", "Start/stop": "Старт/стоп", "All on/off": "Все вкл/выкл",
    "Restart": "Рестарт", "Next": "След.", "Prev": "Пред.", "−60s": "−60с", "+60s": "+60с",
    "Record": "Запись", "Queue": "Очередь", "Rename": "Имя", "Delete": "Удалить",
    "Quality": "Качество", "Mode": "Режим", "Kick": "Кик", "Kick all": "Кик всех",
    "Copy mpv": "Копир. mpv", "Copy journal": "Копир. журнал", "Settings": "Настройки",
    "Components": "Компоненты", "Reset cfg": "Сброс кфг", "Log": "Журнал", "Quit": "Выход",
    "Help": "Помощь", "Cancel": "Отмена", "Close": "Закрыть", "OK": "OK", "Save": "Сохранить",
    "Yes": "Да", "No": "Нет", "Paste": "Вставить", "To favourites": "В избранное",
    "From clipboard": "Из буфера", "Play this": "Играть", "Remove": "Удалить",
    "Up": "Выше", "Down": "Ниже", "Own copy": "Своя копия", "Test YouTube": "Проверить YouTube",
    "Update yt-dlp": "Обновить yt-dlp", "Update textual": "Обновить textual",
    "New stream": "Новый поток", "Stream address": "Адрес потока",
    "Source link": "Ссылка источника", "mpv command": "Команда mpv",
    "Playlist": "Плейлист", "Web page": "Страница", "Journal": "Журнал",
}


# The web page.
RU_WEB = {
    "playing": "играет", "paused": "на паузе", "no players": "нет плееров",
    "waiting for a player": "ждёт плеер", "paused, nobody watching": "пауза, никто не смотрит",
    "getting links": "получаю ссылки", "retrying": "повтор", "finished": "закончен",
    "error": "ошибка", "stopped": "остановлен", "Watch here": "Смотреть здесь",
    "Copy link": "Скопировать ссылку", "Link copied": "Ссылка скопирована", "Start": "Старт",
    "Stop": "Стоп", "Previous": "Предыдущее", "Next in queue": "Следующее",
    "Stop recording": "Остановить запись", "No subtitles": "Без субтитров",
    "+ Add link": "+ Ссылка", "+ New stream from a link": "+ Новый поток по ссылке",
    "Players": "плееров", "live": "эфир",
    "Link to play (YouTube, Twitch, direct URL…)": "Ссылка (YouTube, Twitch, прямая…)",
    "Delete this stream together with its queue?": "Удалить поток вместе с очередью?",
    "No streams yet — create one in the StreamHub window (key n or p).":
        "Потоков пока нет — создай в окне StreamHub (клавиша n или p).",
    "Connection lost": "Нет связи", "loading…": "загрузка…",
    "the stream has ended": "поток закончился", "Playback failed": "Не удалось воспроизвести",
    "This browser cannot play the stream. Open the link in VLC instead.":
        "Этот браузер не умеет играть такой поток. Открой ссылку в VLC.",
}


def main() -> None:
    catalogue = dict(STRINGS)
    catalogue.update(RU_SETTINGS)
    catalogue.update(RU_KEYS)
    catalogue.update(RU_WEB)
    for english, russian in RU_STATES.items():
        catalogue[english] = russian
    for key, english in MODE_HINT.items():
        catalogue[english] = RU_MODES[english]
        assert key  # keep the mapping honest
    for english, russian in RU_KINDS.items():
        assert english in KIND_LABEL.values(), english
        catalogue[english] = russian
    for english, _ in STATE_LABELS.values():
        assert english in catalogue, f"state label not translated: {english}"
    catalogue[HELP] = HELP_RU

    target = Path(__file__).resolve().parents[1] / "streamhub" / "locales" / "ru.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(catalogue, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                      encoding="utf-8")
    print(f"wrote {target} with {len(catalogue)} entries")


if __name__ == "__main__":
    main()
