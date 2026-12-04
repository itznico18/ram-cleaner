
import ctypes
import ctypes.wintypes
import os
import threading
import time
import math

import fenn

app = fenn.Plugin()

# Windows constants
TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_SET_QUOTA = 0x0100
SYSTEM_MEMORY_LIST_INFORMATION = 80
MEMORY_PURGE_STANDBY_LIST = 4

INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

if os.name == "nt":
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.wintypes.DWORD),
        ("cntUsage", ctypes.wintypes.DWORD),
        ("th32ProcessID", ctypes.wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.wintypes.DWORD),
        ("cntThreads", ctypes.wintypes.DWORD),
        ("th32ParentProcessID", ctypes.wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.wintypes.DWORD),
        ("dwMemoryLoad", ctypes.wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def setup_apis():
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [
        ctypes.wintypes.DWORD, ctypes.wintypes.DWORD
    ]

    kernel32.Process32FirstW.restype = ctypes.wintypes.BOOL
    kernel32.Process32FirstW.argtypes = [
        ctypes.wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)
    ]

    kernel32.Process32NextW.restype = ctypes.wintypes.BOOL
    kernel32.Process32NextW.argtypes = [
        ctypes.wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)
    ]

    kernel32.OpenProcess.restype = ctypes.wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [
        ctypes.wintypes.DWORD, ctypes.wintypes.BOOL,
        ctypes.wintypes.DWORD
    ]

    kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
    kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]

    kernel32.GlobalMemoryStatusEx.restype = ctypes.wintypes.BOOL
    kernel32.GlobalMemoryStatusEx.argtypes = [
        ctypes.POINTER(MEMORYSTATUSEX)
    ]

    psapi.EmptyWorkingSet.restype = ctypes.wintypes.BOOL
    psapi.EmptyWorkingSet.argtypes = [ctypes.wintypes.HANDLE]

    ntdll.NtSetSystemInformation.restype = ctypes.c_long
    ntdll.NtSetSystemInformation.argtypes = [
        ctypes.c_int, ctypes.c_void_p, ctypes.wintypes.ULONG
    ]


if os.name == "nt":
    setup_apis()


clean_lock = threading.Lock()
cleaning = False
transitioning = False
transition_colors = None

# Cleaning pulse state
pulse_value = 0.0
pulse_start_time = 0.0
pulse_running = False


# ---------------- RAM MONITOR ----------------

def memory_snapshot():
    if os.name != "nt":
        return None

    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(status)

    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None

    return {
        "usage": int(status.dwMemoryLoad),
        "total": status.ullTotalPhys,
        "available": status.ullAvailPhys
    }


def get_ram_usage():
    data = memory_snapshot()
    if data is None:
        return 0
    return max(0, min(100, data["usage"]))


# ---------------- COLOURS ----------------

def hex_to_rgb(value):
    try:
        value = value.strip().lstrip("#")
        if len(value) == 8:
            value = value[:6]
        if len(value) != 6:
            raise ValueError
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return (124, 92, 255)


def rgb_to_hex(rgb):
    return "#{:02X}{:02X}{:02X}".format(
        *[max(0, min(255, int(v))) for v in rgb]
    )


def blend_color(start, end, amount):
    return tuple(
        int(a + (b - a) * amount)
        for a, b in zip(start, end)
    )


def get_accent_pair():
    accent = hex_to_rgb(app.accent)
    accent_light = blend_color(accent, (255, 255, 255), 0.30)
    return accent, accent_light


def get_gradient_colors():
    if transition_colors is not None:
        return transition_colors

    if cleaning:
        return (30, 180, 95), (105, 255, 155)

    return get_accent_pair()


def get_end_animation_stages():
    accent, accent_light = get_accent_pair()

    green = (30, 180, 95)
    light_green = (105, 255, 155)

    dark_green = (20, 120, 65)
    light_dark_green = (65, 185, 105)

    darker_green = (10, 70, 38)
    light_darker_green = (35, 115, 65)

    darker_accent = blend_color(accent, (0, 0, 0), 0.65)
    light_darker_accent = blend_color(
        accent_light, (0, 0, 0), 0.65
    )

    dark_accent = blend_color(accent, (0, 0, 0), 0.35)
    light_dark_accent = blend_color(
        accent_light, (0, 0, 0), 0.35
    )

    return [
        (green, light_green),
        (dark_green, light_dark_green),
        (darker_green, light_darker_green),
        (darker_accent, light_darker_accent),
        (dark_accent, light_dark_accent),
        (accent, accent_light),
    ]


def animate_to_green():
    global transition_colors

    accent, accent_light = get_accent_pair()

    dark_accent = blend_color(accent, (0, 0, 0), 0.35)
    light_dark_accent = blend_color(
        accent_light, (0, 0, 0), 0.35
    )

    darker_accent = blend_color(accent, (0, 0, 0), 0.65)
    light_darker_accent = blend_color(
        accent_light, (0, 0, 0), 0.65
    )

    darker_green = (10, 70, 38)
    light_darker_green = (35, 115, 65)

    dark_green = (20, 120, 65)
    light_dark_green = (65, 185, 105)

    green = (30, 180, 95)
    light_green = (105, 255, 155)

    stages = [
        (accent, accent_light),
        (dark_accent, light_dark_accent),
        (darker_accent, light_darker_accent),
        (darker_green, light_darker_green),
        (dark_green, light_dark_green),
        (green, light_green),
    ]

    frames_per_stage = 8
    frame_delay = 0.008

    for stage_index in range(len(stages) - 1):
        start_pair = stages[stage_index]
        end_pair = stages[stage_index + 1]

        for frame in range(1, frames_per_stage + 1):
            progress = frame / frames_per_stage
            progress = progress * progress * (3 - 2 * progress)

            transition_colors = (
                blend_color(start_pair[0], end_pair[0], progress),
                blend_color(start_pair[1], end_pair[1], progress)
            )

            draw_tile()
            time.sleep(frame_delay)

    transition_colors = None


def animate_back_to_accent():
    global transition_colors

    stages = get_end_animation_stages()

    frames_per_stage = 12
    frame_delay = 0.025

    for stage_index in range(len(stages) - 1):
        start_pair = stages[stage_index]
        end_pair = stages[stage_index + 1]

        for frame in range(1, frames_per_stage + 1):
            progress = frame / frames_per_stage
            progress = progress * progress * (3 - 2 * progress)

            transition_colors = (
                blend_color(start_pair[0], end_pair[0], progress),
                blend_color(start_pair[1], end_pair[1], progress)
            )

            draw_tile()
            time.sleep(frame_delay)

    transition_colors = None
    draw_tile()


# ---------------- CLEANING PULSE ----------------

def update_pulse():
    global pulse_value

    elapsed = time.monotonic() - pulse_start_time
    pulse_value = (math.sin((elapsed / 1.6) * math.tau) + 1) / 2


def pulse_loop():
    global pulse_running

    while pulse_running:
        if cleaning and not transitioning:
            update_pulse()
            draw_tile()

        time.sleep(0.04)


def start_pulse():
    global pulse_running, pulse_start_time, pulse_value

    pulse_start_time = time.monotonic()
    pulse_value = 0.0
    pulse_running = True

    threading.Thread(
        target=pulse_loop,
        daemon=True
    ).start()


def stop_pulse():
    global pulse_running, pulse_value

    pulse_running = False
    pulse_value = 0.0


# ---------------- TILE LAYOUT ----------------

tile_size = "normal"
tile_width = 58
tile_height = 58


def get_tile_geometry():
    size_name = str(tile_size).lower()
    width = max(58, int(tile_width or 58))
    height = max(58, int(tile_height or 58))

    is_wide = size_name == "wide" or width > height * 1.5
    is_big = size_name in ("big", "large") or (height >= 90 and not is_wide)

    if is_wide:
        loop_width = max(101, width - 23)
        loop_height = max(30, height - 20)
        loop_radius = min(13, loop_height / 2)

        center_x = width / 2
        center_y = height / 2 - 9
        icon_size = 22
        ring_width = 3

        return (
            width, height, center_x, center_y,
            loop_width, loop_height, loop_radius,
            icon_size, ring_width, True
        )

    elif is_big:
        center_x = width / 2
        center_y = height / 2
        radius = min(55, (min(width, height) / 2) - 8)
        radius = max(21, radius)
        icon_size = min(85, int(radius * 1.25))
        ring_width = 3.5

    else:
        width = 58
        height = 58
        center_x = 22
        center_y = 23
        radius = 21
        icon_size = 27
        ring_width = 2.5

    return (
        width, height, center_x, center_y,
        radius, radius, 0,
        icon_size, ring_width, False
    )


# ---------------- NFC RECTANGLE PATH ----------------

def rounded_rectangle_points(cx, cy, width, height, radius):
    left = cx - width / 2
    right = cx + width / 2
    top = cy - height / 2
    bottom = cy + height / 2

    radius = max(3, min(radius, width / 2, height / 2))
    points = []

    def add_line(start, end):
        distance = math.hypot(
            end[0] - start[0],
            end[1] - start[1]
        )
        steps = max(1, int(distance / 3))

        for i in range(steps):
            t = i / steps
            points.append((
                start[0] + (end[0] - start[0]) * t,
                start[1] + (end[1] - start[1]) * t
            ))

    def add_corner(corner_x, corner_y, start_angle):
        for i in range(13):
            angle = math.radians(start_angle + i * 90 / 12)
            points.append((
                corner_x + math.cos(angle) * radius,
                corner_y + math.sin(angle) * radius
            ))

    # Build the rounded rectangle path.
    add_line(
        (left + radius, top),
        (right - radius, top)
    )
    add_corner(right - radius, top + radius, -90)

    add_line(
        (right, top + radius),
        (right, bottom - radius)
    )
    add_corner(right - radius, bottom - radius, 0)

    add_line(
        (right - radius, bottom),
        (left + radius, bottom)
    )
    add_corner(left + radius, bottom - radius, 90)

    add_line(
        (left, bottom - radius),
        (left, top + radius)
    )
    add_corner(left + radius, top + radius, 180)

    # Rotate the path so progress begins at the TOP-CENTER.
    start_index = min(
        range(len(points)),
        key=lambda i: (
            (points[i][0] - cx) ** 2 +
            (points[i][1] - top) ** 2
        )
    )

    points = points[start_index:] + points[:start_index]

    return points


def path_length(points):
    total = 0.0

    for i in range(len(points)):
        a = points[i]
        b = points[(i + 1) % len(points)]
        total += math.hypot(b[0] - a[0], b[1] - a[1])

    return total


def draw_path_progress(points, fraction, color, width, shapes):
    if not points or fraction <= 0:
        return

    fraction = max(0.0, min(1.0, fraction))
    total = path_length(points)
    target = total * fraction

    travelled = 0.0

    for i in range(len(points)):
        a = points[i]
        b = points[(i + 1) % len(points)]

        segment_length = math.hypot(
            b[0] - a[0],
            b[1] - a[1]
        )

        if segment_length <= 0:
            continue

        remaining = target - travelled

        if remaining <= 0:
            break

        if remaining >= segment_length:
            end = b
        else:
            t = remaining / segment_length
            end = (
                a[0] + (b[0] - a[0]) * t,
                a[1] + (b[1] - a[1]) * t
            )

        shapes.append(
            fenn.line(
                [a, end],
                color=color,
                width=width
            )
        )

        travelled += segment_length

        if remaining < segment_length:
            break


# ---------------- TILE DRAWING ----------------

def draw_tile():
    usage = get_ram_usage()

    (
        width, height, center_x, center_y,
        radius, loop_height, loop_radius,
        icon_size, ring_width, is_wide
    ) = get_tile_geometry()

    pulse = pulse_value if cleaning and not transitioning else 0.0

    active_width = ring_width + (pulse * 0.4)
    glow_width = active_width + 0.1

    start_color, end_color = get_gradient_colors()

    shapes = []

    if is_wide:
        points = rounded_rectangle_points(
            center_x,
            center_y,
            radius,
            loop_height,
            loop_radius
        )

        # Inactive antenna track.
        shapes.append(
            fenn.line(
                points,
                color="#454545",
                width=ring_width,
                closed=True
            )
        )

        progress = usage / 100

        if progress > 0:
            if cleaning and not transitioning:
                glow_color = rgb_to_hex(
                    blend_color(
                        (20, 100, 55),
                        (70, 255, 145),
                        pulse
                    )
                )

                draw_path_progress(
                    points,
                    progress,
                    glow_color,
                    glow_width,
                    shapes
                )

            total = path_length(points)
            target = total * progress
            travelled = 0.0

            for i in range(len(points)):
                a = points[i]
                b = points[(i + 1) % len(points)]

                distance = math.hypot(
                    b[0] - a[0],
                    b[1] - a[1]
                )

                if distance <= 0:
                    continue

                remaining = target - travelled

                if remaining <= 0:
                    break

                end = b if remaining >= distance else (
                    a[0] + (b[0] - a[0]) * (remaining / distance),
                    a[1] + (b[1] - a[1]) * (remaining / distance)
                )

                amount = min(1.0, travelled / max(1, total))
                color = rgb_to_hex(
                    blend_color(start_color, end_color, amount)
                )

                shapes.append(
                    fenn.line(
                        [a, end],
                        color=color,
                        width=active_width
                    )
                )

                travelled += distance

                if remaining < distance:
                    break

    else:
        shapes.append(
            fenn.arc(
                center_x, center_y, radius,
                0, 359.9,
                color="#454545",
                width=ring_width
            )
        )

        progress_angle = (usage / 100) * 360

        if progress_angle > 0:
            if cleaning and not transitioning:
                glow_color = rgb_to_hex(
                    blend_color(
                        (20, 100, 55),
                        (70, 255, 145),
                        pulse
                    )
                )

                shapes.append(
                    fenn.arc(
                        center_x, center_y, radius,
                        0, min(progress_angle, 359.9),
                        color=glow_color,
                        width=glow_width
                    )
                )

            segments = 48

            for i in range(segments):
                segment_start = (i / segments) * progress_angle
                segment_end = ((i + 1) / segments) * progress_angle

                if segment_start >= progress_angle:
                    break

                amount = i / max(1, segments - 1)
                color = rgb_to_hex(
                    blend_color(start_color, end_color, amount)
                )

                shapes.append(
                    fenn.arc(
                        center_x, center_y, radius,
                        segment_start,
                        min(segment_end + 0.8, 359.9),
                        color=color,
                        width=active_width
                    )
                )

    shapes.append(
        fenn.glyph(
            center_x,
            center_y,
            "paint-brush-household",
            size=icon_size,
            color="text"
        )
    )

    app.tile(
        fenn.canvas(
            width=width,
            height=height,
            shapes=shapes
        )
    )


# ---------------- RAM CLEANUP ----------------

def trim_process_working_sets():
    snapshot = kernel32.CreateToolhelp32Snapshot(
        TH32CS_SNAPPROCESS, 0
    )

    snapshot_value = ctypes.cast(
        snapshot, ctypes.c_void_p
    ).value

    if snapshot_value == INVALID_HANDLE_VALUE:
        return 0, 0

    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)

    current_pid = os.getpid()
    trimmed = 0
    skipped = 0

    try:
        ok = kernel32.Process32FirstW(
            snapshot, ctypes.byref(entry)
        )

        while ok:
            pid = int(entry.th32ProcessID)

            if pid != current_pid:
                handle = kernel32.OpenProcess(
                    PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA,
                    False, pid
                )

                if handle:
                    try:
                        if psapi.EmptyWorkingSet(handle):
                            trimmed += 1
                        else:
                            skipped += 1
                    finally:
                        kernel32.CloseHandle(handle)
                else:
                    skipped += 1

            ok = kernel32.Process32NextW(
                snapshot, ctypes.byref(entry)
            )

    finally:
        kernel32.CloseHandle(snapshot)

    return trimmed, skipped


def purge_standby_list():
    action = ctypes.c_int(MEMORY_PURGE_STANDBY_LIST)

    status = ntdll.NtSetSystemInformation(
        SYSTEM_MEMORY_LIST_INFORMATION,
        ctypes.byref(action),
        ctypes.sizeof(action)
    )

    return status >= 0, status


# ---------------- CLEANUP ACTION ----------------

def do_clean():
    global cleaning, transitioning, transition_colors

    if os.name != "nt":
        app.log("RAM Cleaner only supports Windows.", "error")
        return

    if not clean_lock.acquire(False):
        return

    cleaning = False
    transitioning = True
    transition_colors = None

    try:
        animate_to_green()
    except Exception as exc:
        app.log("Click animation error: %s" % exc, "warning")

    cleaning = True
    transitioning = False
    transition_colors = None

    start_pulse()
    draw_tile()

    try:
        before = memory_snapshot()

        trimmed, skipped = trim_process_working_sets()
        standby_ok, nt_status = purge_standby_list()

        after = memory_snapshot()

        app.log("===== RAM CLEANER =====")
        app.log("Processes trimmed: %d" % trimmed)
        app.log("Processes skipped: %d" % skipped)

        if standby_ok:
            app.log("Standby list purge succeeded.")
        else:
            app.log(
                "Standby purge failed: 0x%08X" %
                (nt_status & 0xFFFFFFFF),
                "warning"
            )

        if before and after:
            change = after["available"] - before["available"]
            app.log(
                "Available RAM change: %+.0f MB" %
                (change / (1024 ** 2))
            )

        app.log("RAM cleanup finished.")
        app.log("=======================")

    except Exception as exc:
        app.log(
            "RAM Cleaner error: %s: %s" %
            (type(exc).__name__, exc),
            "error"
        )

    finally:
        time.sleep(3)

        stop_pulse()
        cleaning = False
        transitioning = True

        try:
            animate_back_to_accent()
        finally:
            stop_pulse()
            transition_colors = None
            transitioning = False
            cleaning = False
            app.active(False)
            draw_tile()
            clean_lock.release()


# ---------------- FENN EVENTS ----------------

@app.on_message("tile_click")
def on_tile_click(message):
    if not cleaning and not transitioning:
        threading.Thread(
            target=do_clean,
            daemon=True
        ).start()


@app.on_message("hello")
def on_hello(message):
    draw_tile()


@app.on_message("theme")
def on_theme(message):
    draw_tile()


@app.on_message("layout")
def on_layout(message):
    global tile_size, tile_width, tile_height

    if isinstance(message, dict) and message.get("target", "tile") == "tile":
        tile_size = message.get("size", getattr(app, "tile_size", tile_size))
        tile_width = message.get("width", getattr(app, "tile_width", tile_width))
        tile_height = message.get("height", getattr(app, "tile_height", tile_height))
    else:
        tile_size = getattr(app, "tile_size", tile_size)
        tile_width = getattr(app, "tile_width", tile_width)
        tile_height = getattr(app, "tile_height", tile_height)

    draw_tile()


# ---------------- LIVE RAM REFRESH ----------------

def refresh_tile():
    if not cleaning and not transitioning:
        draw_tile()


app.every(2, refresh_tile)

draw_tile()
app.run()
