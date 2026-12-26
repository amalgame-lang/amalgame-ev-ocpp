/*
 * amalgame-ev-ocpp — small C helpers for the Amalgame sources
 * (clock, ids, UTF-8 length, date-time check) and the generated
 * validation tables. The OCPP logic itself is in the .am files.
 */
#ifndef AMALGAME_EV_OCPP_H
#define AMALGAME_EV_OCPP_H

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <math.h>
#include <pthread.h>
#ifndef _WIN32
#include <fcntl.h>
#include <unistd.h>
#include <sys/time.h>
#endif

#include "Amalgame_Ev_Ocpp_Schemas.h"

/* Wall clock as RFC 3339 UTC with milliseconds: 2026-12-25T10:00:00.123Z */
static inline char* amocpp_now_iso(void) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    struct tm tmv;
    time_t secs = ts.tv_sec;
#ifdef _WIN32
    gmtime_s(&tmv, &secs);
#else
    gmtime_r(&secs, &tmv);
#endif
    char* b = (char*) GC_MALLOC_ATOMIC(32);
    snprintf(b, 32, "%04d-%02d-%02dT%02d:%02d:%02d.%03dZ",
             tmv.tm_year + 1900, tmv.tm_mon + 1, tmv.tm_mday,
             tmv.tm_hour, tmv.tm_min, tmv.tm_sec, (int)(ts.tv_nsec / 1000000));
    return b;
}

static inline int64_t amocpp_mono_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t) ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static inline int64_t amocpp_mono_us(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t) ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}

/* Message ids: a per-process random prefix + a counter. Unique for the
 * life of the process, at most 36 characters (the OCPP 2.x limit). */
static inline char* amocpp_next_id(void) {
    static uint64_t prefix = 0;
    static uint64_t counter = 0;
    static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
    pthread_mutex_lock(&lock);
    if (prefix == 0) {
        uint64_t r = 0;
#ifndef _WIN32
        int fd = open("/dev/urandom", O_RDONLY);
        if (fd >= 0) { if (read(fd, &r, sizeof r) != (ssize_t) sizeof r) r = 0; close(fd); }
#endif
        if (r == 0) r = (uint64_t) time(NULL) * 2654435761u ^ (uint64_t)(uintptr_t) &r;
        prefix = r | 1;
    }
    uint64_t n = ++counter;
    pthread_mutex_unlock(&lock);
    char* b = (char*) GC_MALLOC_ATOMIC(40);
    snprintf(b, 40, "%08x-%llu", (unsigned)(prefix & 0xffffffffu), (unsigned long long) n);
    return b;
}

/* Number of code points of a UTF-8 string (JSON schema maxLength counts
 * characters, not bytes). */
static inline int64_t amocpp_utf8_len(const char* s) {
    int64_t n = 0;
    if (!s) return 0;
    for (; *s; s++) if (((unsigned char) *s & 0xC0) != 0x80) n++;
    return n;
}

/* s cut to at most max bytes, on a UTF-8 character boundary. */
static inline char* amocpp_utf8_cut(const char* s, int64_t max) {
    if (!s) return (char*) "";
    size_t n = strlen(s);
    if ((int64_t) n <= max) return (char*) s;
    size_t k = (size_t) max;
    while (k > 0 && (((unsigned char) s[k]) & 0xC0) == 0x80) k--;
    char* b = (char*) GC_MALLOC_ATOMIC(k + 1);
    memcpy(b, s, k); b[k] = 0;
    return b;
}

/* Validation tables, parsed once per process (and per C translation
 * unit: a second copy costs one more parse, nothing else). */
static void* amocpp_tables[3];
static inline void* amocpp_table_get(int64_t v) {
    return amocpp_tables[v == 16 ? 0 : v == 201 ? 1 : 2];
}
static inline void amocpp_table_set(int64_t v, void* t) {
    amocpp_tables[v == 16 ? 0 : v == 201 ? 1 : 2] = t;
}

/* RFC 3339 date-time: YYYY-MM-DDThh:mm:ss[.frac](Z|+hh:mm|-hh:mm).
 * Lower-case t / z accepted (RFC 3339 §5.6 note). */
static inline int amocpp_is_datetime(const char* s) {
    if (!s) return 0;
    int i;
    for (i = 0; i < 19; i++) {
        char c = s[i];
        if (c == 0) return 0;
        if (i == 4 || i == 7) { if (c != '-') return 0; }
        else if (i == 10) { if (c != 'T' && c != 't' && c != ' ') return 0; }
        else if (i == 13 || i == 16) { if (c != ':') return 0; }
        else if (c < '0' || c > '9') return 0;
    }
    int mo = (s[5] - '0') * 10 + (s[6] - '0');
    int d  = (s[8] - '0') * 10 + (s[9] - '0');
    int h  = (s[11] - '0') * 10 + (s[12] - '0');
    int mi = (s[14] - '0') * 10 + (s[15] - '0');
    int se = (s[17] - '0') * 10 + (s[18] - '0');
    if (mo < 1 || mo > 12 || d < 1 || d > 31 || h > 23 || mi > 59 || se > 60) return 0;
    const char* p = s + 19;
    if (*p == '.') {
        p++;
        if (*p < '0' || *p > '9') return 0;
        while (*p >= '0' && *p <= '9') p++;
    }
    if (*p == 'Z' || *p == 'z') return p[1] == 0;
    if (*p == '+' || *p == '-') {
        if (p[1] < '0' || p[1] > '9' || p[2] < '0' || p[2] > '9' || p[3] != ':'
            || p[4] < '0' || p[4] > '9' || p[5] < '0' || p[5] > '9') return 0;
        return p[6] == 0;
    }
    return 0;
}

/* multipleOf for JSON numbers (1.6 uses 0.1), with a tolerance for the
 * binary representation of decimal fractions. */
static inline int amocpp_is_multiple(double x, double m) {
    if (m <= 0) return 1;
    double q = x / m;
    return fabs(q - nearbyint(q)) < 1e-6;
}

static inline const char* amocpp_schema_text(int64_t v) {
    if (v == 16)  return amocpp_schema_v16;
    if (v == 201) return amocpp_schema_v201;
    return amocpp_schema_v21;
}

#endif
