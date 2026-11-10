/*
 * Gravity AI - native macOS input controller.
 *
 * Compiled by backend/computer_control.py on first use, and pre-built into the
 * .app bundle by native/build_app.sh.
 *
 *   clang -O2 macos_controller.c -framework ApplicationServices \
 *         -framework CoreGraphics -framework CoreFoundation -o macos_controller
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <unistd.h>
#include <stdbool.h>
#include <CoreFoundation/CoreFoundation.h>
#include <CoreGraphics/CoreGraphics.h>
#include <ApplicationServices/ApplicationServices.h>

static void json_escape(const char *src, char *dst, size_t dst_size) {
    size_t j = 0;
    for (size_t i = 0; src[i] && j + 2 < dst_size; i++) {
        unsigned char c = (unsigned char)src[i];
        if (c == '"' || c == '\\') {
            dst[j++] = '\\';
            dst[j++] = (char)c;
        } else if (c == '\n') {
            dst[j++] = '\\'; dst[j++] = 'n';
        } else if (c == '\r') {
            dst[j++] = '\\'; dst[j++] = 'r';
        } else if (c == '\t') {
            dst[j++] = '\\'; dst[j++] = 't';
        } else if (c < 0x20) {
            j += snprintf(dst + j, dst_size - j, "\\u%04x", c);
        } else {
            dst[j++] = (char)c;
        }
    }
    dst[j] = '\0';
}

static bool full_disk_access(void) {
    const char *home = getenv("HOME");
    if (!home) return false;
    char path[1024];
    snprintf(path, sizeof(path), "%s/Library/Application Support/com.apple.TCC/TCC.db", home);
    FILE *f = fopen(path, "rb");
    if (f) { fclose(f); return true; }
    return false;
}

static bool screen_recording(void) {
#if defined(__MAC_10_15) && __MAC_OS_X_VERSION_MAX_ALLOWED >= 101500
    return CGPreflightScreenCaptureAccess();
#else
    return true;
#endif
}

static int check_permissions(void) {
    bool trusted = AXIsProcessTrusted();
    bool screen = screen_recording();
    bool fda = full_disk_access();
    printf("{\"accessibility\": %s, \"screen_recording\": %s, \"full_disk_access\": %s}\n",
           trusted ? "true" : "false", screen ? "true" : "false", fda ? "true" : "false");
    return 0;
}

static int request_permissions(void) {
    const void *keys[] = { kAXTrustedCheckOptionPrompt };
    const void *values[] = { kCFBooleanTrue };
    CFDictionaryRef options = CFDictionaryCreate(kCFAllocatorDefault, keys, values, 1,
        &kCFCopyStringDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    bool trusted = AXIsProcessTrustedWithOptions(options);
    CFRelease(options);

#if defined(__MAC_10_15) && __MAC_OS_X_VERSION_MAX_ALLOWED >= 101500
    bool screen = CGPreflightScreenCaptureAccess();
    if (!screen) CGRequestScreenCaptureAccess();
#else
    bool screen = true;
#endif

    if (!trusted) {
        system("open \"x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility\"");
    }
    printf("{\"prompted\": true, \"accessibility\": %s, \"screen_recording\": %s}\n",
           trusted ? "true" : "false", screen ? "true" : "false");
    return 0;
}

static int open_pane(const char *pane) {
    char url[512];
    if (strcmp(pane, "accessibility") == 0) {
        snprintf(url, sizeof(url), "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility");
    } else if (strcmp(pane, "screen") == 0) {
        snprintf(url, sizeof(url), "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture");
    } else if (strcmp(pane, "microphone") == 0) {
        snprintf(url, sizeof(url), "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone");
    } else if (strcmp(pane, "speech_recognition") == 0) {
        snprintf(url, sizeof(url), "x-apple.systempreferences:com.apple.preference.security?Privacy_SpeechRecognition");
    } else if (strcmp(pane, "full_disk") == 0) {
        snprintf(url, sizeof(url), "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles");
    } else if (strcmp(pane, "automation") == 0) {
        snprintf(url, sizeof(url), "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation");
    } else if (strcmp(pane, "notifications") == 0) {
        snprintf(url, sizeof(url), "x-apple.systempreferences:com.apple.preference.notifications");
    } else {
        printf("{\"error\": \"unknown pane\"}\n");
        return 1;
    }
    char cmd[700];
    snprintf(cmd, sizeof(cmd), "open \"%s\"", url);
    system(cmd);
    printf("{\"status\": \"success\", \"opened\": \"%s\"}\n", pane);
    return 0;
}

static int get_mouse(void) {
    CGEventRef event = CGEventCreate(NULL);
    if (!event) { printf("{\"error\": \"CGEventCreate failed\"}\n"); return 1; }
    CGPoint loc = CGEventGetLocation(event);
    CFRelease(event);
    printf("{\"x\": %.1f, \"y\": %.1f}\n", loc.x, loc.y);
    return 0;
}

static int get_screen_size(void) {
    CGRect bounds = CGDisplayBounds(CGMainDisplayID());
    printf("{\"width\": %.0f, \"height\": %.0f}\n", bounds.size.width, bounds.size.height);
    return 0;
}

static int list_displays(void) {
    uint32_t count = 0;
    if (CGGetActiveDisplayList(0, NULL, &count) != kCGErrorSuccess || count == 0) {
        printf("{\"displays\": []}\n");
        return 0;
    }
    if (count > 16) count = 16;
    CGDirectDisplayID ids[16];
    CGGetActiveDisplayList(count, ids, &count);
    CGDirectDisplayID main_id = CGMainDisplayID();
    printf("{\"displays\": [");
    for (uint32_t i = 0; i < count; i++) {
        CGRect bounds = CGDisplayBounds(ids[i]);
        printf("%s{\"index\": %u, \"id\": %u, \"x\": %.0f, \"y\": %.0f, \"width\": %.0f, \"height\": %.0f, \"main\": %s}",
               i == 0 ? "" : ", ", i + 1, (unsigned)ids[i], bounds.origin.x, bounds.origin.y,
               bounds.size.width, bounds.size.height, ids[i] == main_id ? "true" : "false");
    }
    printf("]}\n");
    return 0;
}

static int move_mouse(float x, float y) {
    CGEventRef cur = CGEventCreate(NULL);
    CGPoint start = CGEventGetLocation(cur);
    CFRelease(cur);
    int steps = 12;
    for (int i = 1; i <= steps; i++) {
        float t = (float)i / steps;
        CGPoint pt = CGPointMake(start.x + (x - start.x) * t, start.y + (y - start.y) * t);
        CGEventRef evt = CGEventCreateMouseEvent(NULL, kCGEventMouseMoved, pt, kCGMouseButtonLeft);
        CGEventPost(kCGHIDEventTap, evt);
        CFRelease(evt);
        usleep(4000);
    }
    CGPoint pt = CGPointMake(x, y);
    CGEventRef evt = CGEventCreateMouseEvent(NULL, kCGEventMouseMoved, pt, kCGMouseButtonLeft);
    CGEventPost(kCGHIDEventTap, evt);
    CFRelease(evt);
    printf("{\"status\": \"success\", \"x\": %.1f, \"y\": %.1f}\n", x, y);
    return 0;
}

static int mouse_click(float x, float y, CGMouseButton button, int count) {
    move_mouse(x, y);
    usleep(20000);
    CGPoint pt = CGPointMake(x, y);
    CGEventType down = (button == kCGMouseButtonRight) ? kCGEventRightMouseDown : kCGEventLeftMouseDown;
    CGEventType up = (button == kCGMouseButtonRight) ? kCGEventRightMouseUp : kCGEventLeftMouseUp;
    for (int i = 1; i <= count; i++) {
        CGEventRef d = CGEventCreateMouseEvent(NULL, down, pt, button);
        CGEventSetIntegerValueField(d, kCGMouseEventClickState, i);
        CGEventPost(kCGHIDEventTap, d);
        CFRelease(d);
        usleep(12000);
        CGEventRef u = CGEventCreateMouseEvent(NULL, up, pt, button);
        CGEventSetIntegerValueField(u, kCGMouseEventClickState, i);
        CGEventPost(kCGHIDEventTap, u);
        CFRelease(u);
        if (i < count) usleep(45000);
    }
    printf("{\"status\": \"success\", \"x\": %.1f, \"y\": %.1f, \"clicks\": %d}\n", x, y, count);
    return 0;
}

static int drag_mouse(float x1, float y1, float x2, float y2) {
    move_mouse(x1, y1);
    usleep(20000);
    CGPoint start = CGPointMake(x1, y1);
    CGEventRef d = CGEventCreateMouseEvent(NULL, kCGEventLeftMouseDown, start, kCGMouseButtonLeft);
    CGEventPost(kCGHIDEventTap, d);
    CFRelease(d);
    int steps = 16;
    for (int i = 1; i <= steps; i++) {
        float t = (float)i / steps;
        CGPoint pt = CGPointMake(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t);
        CGEventRef evt = CGEventCreateMouseEvent(NULL, kCGEventLeftMouseDragged, pt, kCGMouseButtonLeft);
        CGEventPost(kCGHIDEventTap, evt);
        CFRelease(evt);
        usleep(8000);
    }
    CGPoint end = CGPointMake(x2, y2);
    CGEventRef u = CGEventCreateMouseEvent(NULL, kCGEventLeftMouseUp, end, kCGMouseButtonLeft);
    CGEventPost(kCGHIDEventTap, u);
    CFRelease(u);
    printf("{\"status\": \"success\", \"from\": [%.1f, %.1f], \"to\": [%.1f, %.1f]}\n", x1, y1, x2, y2);
    return 0;
}

static int scroll(int amount) {
    CGEventRef evt = CGEventCreateScrollWheelEvent(NULL, kCGScrollEventUnitLine, 1, amount);
    CGEventPost(kCGHIDEventTap, evt);
    CFRelease(evt);
    printf("{\"status\": \"success\", \"scroll\": %d}\n", amount);
    return 0;
}

static int type_text(const char *text) {
    if (!text || !*text) { printf("{\"status\": \"success\", \"length\": 0}\n"); return 0; }
    CFStringRef str = CFStringCreateWithCString(kCFAllocatorDefault, text, kCFStringEncodingUTF8);
    if (!str) {
        printf("{\"error\": \"invalid UTF-8\"}\n");
        return 1;
    }
    CFIndex length = CFStringGetLength(str);
    UniChar *buffer = malloc(sizeof(UniChar) * (length + 1));
    if (!buffer) { CFRelease(str); printf("{\"error\": \"out of memory\"}\n"); return 1; }
    CFStringGetCharacters(str, CFRangeMake(0, length), buffer);

    for (CFIndex i = 0; i < length; i++) {
        UniChar c = buffer[i];
        if (c == '\n' || c == '\r') {
            CGEventRef d = CGEventCreateKeyboardEvent(NULL, 36, true);
            CGEventPost(kCGHIDEventTap, d); CFRelease(d);
            usleep(8000);
            CGEventRef u = CGEventCreateKeyboardEvent(NULL, 36, false);
            CGEventPost(kCGHIDEventTap, u); CFRelease(u);
            usleep(12000);
            continue;
        }
        CGEventRef d = CGEventCreateKeyboardEvent(NULL, 0, true);
        CGEventKeyboardSetUnicodeString(d, 1, &c);
        CGEventPost(kCGHIDEventTap, d);
        CFRelease(d);
        usleep(4000);
        CGEventRef u = CGEventCreateKeyboardEvent(NULL, 0, false);
        CGEventKeyboardSetUnicodeString(u, 1, &c);
        CGEventPost(kCGHIDEventTap, u);
        CFRelease(u);
        usleep(7000);
    }
    free(buffer);
    CFRelease(str);
    printf("{\"status\": \"success\", \"length\": %ld}\n", (long)length);
    return 0;
}

static int press_combo(const char *combo) {
    CGKeyCode code = 0;
    CGEventFlags flags = 0;
    char key[128];
    snprintf(key, sizeof(key), "%s", combo);
    for (char *p = key; *p; p++) if (*p >= 'A' && *p <= 'Z') *p += 32;

    if (strstr(key, "cmd+") == key || strstr(key, "command+") == key) {
        flags |= kCGEventFlagMaskCommand;
        memmove(key, key + (strstr(key, "cmd+") == key ? 4 : 8), strlen(key));
    }
    if (strstr(key, "shift+") == key) {
        flags |= kCGEventFlagMaskShift;
        memmove(key, key + 6, strlen(key));
    }
    if (strstr(key, "ctrl+") == key || strstr(key, "control+") == key) {
        flags |= kCGEventFlagMaskControl;
        memmove(key, key + (strstr(key, "ctrl+") == key ? 5 : 8), strlen(key));
    }
    if (strstr(key, "alt+") == key || strstr(key, "option+") == key) {
        flags |= kCGEventFlagMaskAlternate;
        memmove(key, key + (strstr(key, "alt+") == key ? 4 : 7), strlen(key));
    }

    if (strcasecmp(key, "enter") == 0 || strcasecmp(key, "return") == 0) code = 36;
    else if (strcasecmp(key, "tab") == 0) code = 48;
    else if (strcasecmp(key, "space") == 0) code = 49;
    else if (strcasecmp(key, "escape") == 0 || strcasecmp(key, "esc") == 0) code = 53;
    else if (strcasecmp(key, "backspace") == 0 || strcasecmp(key, "delete") == 0) code = 51;
    else if (strcasecmp(key, "forwarddelete") == 0) code = 117;
    else if (strcasecmp(key, "up") == 0) code = 126;
    else if (strcasecmp(key, "down") == 0) code = 125;
    else if (strcasecmp(key, "left") == 0) code = 123;
    else if (strcasecmp(key, "right") == 0) code = 124;
    else if (strcasecmp(key, "home") == 0) code = 115;
    else if (strcasecmp(key, "end") == 0) code = 119;
    else if (strcasecmp(key, "pageup") == 0) code = 116;
    else if (strcasecmp(key, "pagedown") == 0) code = 121;
    else if (strlen(key) == 1) {
        char c = key[0];
        if (c >= 'a' && c <= 'z') code = (CGKeyCode[]){0,11,8,2,14,3,5,4,34,38,40,37,46,45,31,35,12,15,1,17,32,9,13,7,16,6}[c - 'a'];
        else if (c >= '0' && c <= '9') code = (CGKeyCode[]){29,18,19,20,21,23,22,26,28,25}[c - '0'];
        else if (c == '-') code = 27;
        else if (c == '=') code = 24;
        else if (c == '[') code = 33;
        else if (c == ']') code = 30;
        else if (c == ';') code = 41;
        else if (c == '\'') code = 39;
        else if (c == ',') code = 43;
        else if (c == '.') code = 47;
        else if (c == '/') code = 44;
        else if (c == '\\') code = 42;
        else if (c == '`') code = 50;
        else { printf("{\"error\": \"unknown key\"}\n"); return 1; }
    } else {
        printf("{\"error\": \"unknown key: %s\"}\n", key);
        return 1;
    }

    CGEventRef down = CGEventCreateKeyboardEvent(NULL, code, true);
    if (flags) CGEventSetFlags(down, flags);
    CGEventPost(kCGHIDEventTap, down);
    CFRelease(down);
    usleep(18000);
    CGEventRef up = CGEventCreateKeyboardEvent(NULL, code, false);
    if (flags) CGEventSetFlags(up, flags);
    CGEventPost(kCGHIDEventTap, up);
    CFRelease(up);
    printf("{\"status\": \"success\", \"key\": \"%s\"}\n", combo);
    return 0;
}

int main(int argc, char *argv[]) {
    if (argc < 2) {
        printf("Gravity AI native controller\n"
               "  check_permissions | request_permissions | open_pane <pane>\n"
               "  get_mouse | move_mouse x y | click x y | double_click x y | right_click x y\n"
               "  drag x1 y1 x2 y2 | scroll n | type <text> | press_key <combo> | screen_size | displays\n");
        return 0;
    }
    const char *cmd = argv[1];
    if (strcmp(cmd, "check_permissions") == 0) return check_permissions();
    if (strcmp(cmd, "request_permissions") == 0) return request_permissions();
    if (strcmp(cmd, "open_pane") == 0 && argc > 2) return open_pane(argv[2]);
    if (strcmp(cmd, "get_mouse") == 0) return get_mouse();
    if (strcmp(cmd, "screen_size") == 0) return get_screen_size();
    if (strcmp(cmd, "displays") == 0) return list_displays();
    if (strcmp(cmd, "move_mouse") == 0 && argc > 3) return move_mouse(atof(argv[2]), atof(argv[3]));
    if (strcmp(cmd, "click") == 0 && argc > 3) return mouse_click(atof(argv[2]), atof(argv[3]), kCGMouseButtonLeft, 1);
    if (strcmp(cmd, "double_click") == 0 && argc > 3) return mouse_click(atof(argv[2]), atof(argv[3]), kCGMouseButtonLeft, 2);
    if (strcmp(cmd, "right_click") == 0 && argc > 3) return mouse_click(atof(argv[2]), atof(argv[3]), kCGMouseButtonRight, 1);
    if (strcmp(cmd, "drag") == 0 && argc > 5) return drag_mouse(atof(argv[2]), atof(argv[3]), atof(argv[4]), atof(argv[5]));
    if (strcmp(cmd, "scroll") == 0 && argc > 2) return scroll(atoi(argv[2]));
    if (strcmp(cmd, "type") == 0 && argc > 2) return type_text(argv[2]);
    if (strcmp(cmd, "press_key") == 0 && argc > 2) return press_combo(argv[2]);
    printf("{\"error\": \"unknown command or missing arguments\"}\n");
    return 1;
}
