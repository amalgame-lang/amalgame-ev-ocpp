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

/* ════════════════════════════════════════════════════════════════
 *  v0.2.0 — failure containment: guarded calls
 * ════════════════════════════════════════════════════════════════
 *
 * amocpp_guard_call(f, ...) calls an Amalgame closure (a handler, a
 * hook, a task) and returns 0 when it returned, 1 when it threw, 2 on
 * a fault (SIGSEGV / SIGFPE / SIGBUS: a null object, an integer
 * division by zero). The server answers InternalError and goes on.
 *
 * Why this is C and not an Amalgame try/catch (amc 0.9.5):
 *  - amc keeps the catch target in `static AmalgameException _am_ex`
 *    (_runtime.h): one copy per C translation unit, and `amc build`
 *    compiles each package to its own object. A throw in application
 *    code goes to the application's copy; a try in a package sets the
 *    package's copy and never sees it (scratchpad bug 5).
 *  - That target is one global, not one per fiber: a fiber that throws
 *    after it parked can land in the catch of another fiber, on the
 *    other fiber's stack (bug 4).
 * So, on Linux:
 *  - every translation unit that includes this header registers its
 *    _am_ex (a constructor below); while a guard is active they all
 *    point at one "trampoline" target that lives on a small stack of
 *    its own;
 *  - a throw lands on the trampoline, which looks up the innermost
 *    guard of the fiber that is running (the thrower) and jumps there,
 *    on that fiber's own stack;
 *  - a fault is delivered the same way by the signal handler.
 * Elsewhere the guard itself is the target (correct while no other
 * guarded fiber parks in between).
 *
 * Not covered: a try/catch written in application code that spans a
 * park (Sleep, a database query, Station.Call) can still catch another
 * fiber's exception (needs per-fiber state in amc or amalgame-async);
 * a throw in a package that does not include this header; stack
 * overflow (fiber stacks are 64 KiB, without a guard page); a fault
 * inside the allocator or OpenSSL (their state may be corrupt).
 *
 * _FORTIFY_SOURCE (on by default with gcc -O2 on Ubuntu, Fedora...):
 * glibc then compiles every longjmp into __longjmp_chk, which aborts
 * ("longjmp causes uninitialized stack frame") when the target frame
 * is below the current stack pointer on another stack. A throw that
 * lands on the trampoline, or on the guard of another stack, is such
 * a jump. The throw is amc's _am_throw (_runtime.h), compiled in every
 * unit before this header, so it cannot be redirected here at compile
 * time; see amocpp_longjmp_chk below. */
#include <signal.h>
#include <setjmp.h>
#include "Amalgame_Async.h"

#if defined(__linux__) && !defined(AMOCPP_NO_TRAMPOLINE)
#define AMOCPP_TRAMPOLINE 1
#include <ucontext.h>
#else
#define AMOCPP_TRAMPOLINE 0
#endif

typedef struct amocpp_guard {
    jmp_buf               env;      /* libc target (no trampoline) */
    void*                 bjb[5];   /* __builtin_setjmp: trampoline / faults */
    int64_t               fiber;
    struct amocpp_guard*  next;     /* active guards, most recent first */
    struct amocpp_guard*  prev;
    volatile int          how;      /* 1 exception, 2 fault */
    volatile int          sig;
} amocpp_guard;

#define AMOCPP_MAX_TU 32
/* weak: one instance shared by every translation unit */
__attribute__((weak)) AmalgameException* amocpp_tu_ex[AMOCPP_MAX_TU];
__attribute__((weak)) jmp_buf amocpp_tu_saved[AMOCPP_MAX_TU];
__attribute__((weak)) int amocpp_tu_n;
__attribute__((weak)) amocpp_guard* amocpp_active;
__attribute__((weak)) char* amocpp_failure_text;
__attribute__((weak)) volatile int64_t amocpp_fault_count;
__attribute__((weak)) int amocpp_fault_installed;
__attribute__((weak)) jmp_buf amocpp_tramp_env;
__attribute__((weak)) int amocpp_tramp_ready;

__attribute__((constructor)) static void amocpp_register_tu(void) {
    for (int i = 0; i < amocpp_tu_n; i++) if (amocpp_tu_ex[i] == &_am_ex) return;
    if (amocpp_tu_n < AMOCPP_MAX_TU) amocpp_tu_ex[amocpp_tu_n++] = &_am_ex;
}

/* _FORTIFY_SOURCE (glibc): the program links its own __longjmp_chk.
 * Every fortified longjmp / siglongjmp of the program, whatever unit
 * and whatever the include order, calls it: a definition in a regular
 * object wins over the one in libc.so at link time. A jump to the catch
 * target of a registered unit while a guard is active is one this
 * header arranged (to the trampoline or to a guard, possibly on another
 * stack): it goes through the unchecked longjmp. Any other jump is
 * passed to glibc's __longjmp_chk (found with dlsym(RTLD_NEXT)), so it
 * keeps its check. Without _FORTIFY_SOURCE nothing calls it.
 * Define AMOCPP_NO_LONGJMP_CHK to leave it out. */
#if defined(__GLIBC__) && !defined(AMOCPP_NO_LONGJMP_CHK)
#include <dlfcn.h>
typedef void (*amocpp_longjmp_fn)(struct __jmp_buf_tag*, int);
__attribute__((weak)) amocpp_longjmp_fn amocpp_glibc_longjmp_chk;
/* glibc's plain longjmp, named by its symbol: a fortified build
 * renames the C name `longjmp` to __longjmp_chk, not this one. */
extern void amocpp_unchecked_longjmp(struct __jmp_buf_tag* env, int val)
    __asm__("longjmp") __attribute__((noreturn));

__attribute__((constructor)) static void amocpp_longjmp_chk_init(void) {
    /* (void*) -1 is RTLD_NEXT (a GNU extension: <dlfcn.h> only names
     * it with _GNU_SOURCE defined before the first include). Resolved
     * here, not in the jump: dlsym is not async-signal-safe. */
    if (!amocpp_glibc_longjmp_chk)
        amocpp_glibc_longjmp_chk = (amocpp_longjmp_fn) dlsym((void*) -1L, "__longjmp_chk");
}

__attribute__((weak, noreturn)) void amocpp_longjmp_chk(struct __jmp_buf_tag* env, int val)
    __asm__("__longjmp_chk");
__attribute__((weak, noreturn)) void amocpp_longjmp_chk(struct __jmp_buf_tag* env, int val) {
    if (amocpp_active)
        for (int i = 0; i < amocpp_tu_n; i++)
            if (env == amocpp_tu_ex[i]->env) amocpp_unchecked_longjmp(env, val);
    if (amocpp_glibc_longjmp_chk) amocpp_glibc_longjmp_chk(env, val);
    amocpp_unchecked_longjmp(env, val);
}
#endif

static inline int64_t amocpp_fiber_id(void) {
    return _amasync_sched.current ? (int64_t) _amasync_sched.current->id : 0;
}

static inline amocpp_guard* amocpp_innermost(int64_t fiber) {
    for (amocpp_guard* g = amocpp_active; g; g = g->next) if (g->fiber == fiber) return g;
    return NULL;
}

__attribute__((noinline, noreturn)) static void amocpp_deliver(amocpp_guard* g, int how, int sig) {
    g->how = how;
    g->sig = sig;
    __builtin_longjmp(g->bjb, 1);
}

static void amocpp_unhandled(void) {
    for (int i = 0; i < amocpp_tu_n; i++) {
        if (amocpp_tu_ex[i]->active) {
            fprintf(stderr, "Unhandled exception: %s: %s\n", amocpp_tu_ex[i]->type, amocpp_tu_ex[i]->message);
            break;
        }
    }
    fflush(stderr);
    exit(1);
}

#if AMOCPP_TRAMPOLINE
/* The trampoline: a frame on its own stack whose setjmp is the catch
 * target of every registered translation unit while a guard is active.
 * It never returns; each throw re-enters it at the setjmp and leaves
 * by jumping to the thrower's guard. */
__attribute__((weak)) ucontext_t amocpp_tramp_back;
__attribute__((weak)) ucontext_t amocpp_tramp_ctx;

static void amocpp_tramp_fn(void) {
    if (setjmp(amocpp_tramp_env) == 0) {
        setcontext(&amocpp_tramp_back);
    }
    amocpp_guard* g = amocpp_innermost(amocpp_fiber_id());
    if (g) amocpp_deliver(g, 1, 0);
    amocpp_unhandled();
}

static inline void amocpp_tramp_init(void) {
    if (amocpp_tramp_ready) return;
    size_t n = 32768;
    void* stack = malloc(n);
    if (!stack) return;
    getcontext(&amocpp_tramp_ctx);
    amocpp_tramp_ctx.uc_stack.ss_sp = stack;
    amocpp_tramp_ctx.uc_stack.ss_size = n;
    amocpp_tramp_ctx.uc_link = NULL;
    makecontext(&amocpp_tramp_ctx, amocpp_tramp_fn, 0);
    swapcontext(&amocpp_tramp_back, &amocpp_tramp_ctx);
    amocpp_tramp_ready = 1;
}
#endif

/* Point every registered catch target at the trampoline (or at the
 * most recent guard), or back at what it was before the first guard. */
static inline void amocpp_rearm(void) {
    for (int i = 0; i < amocpp_tu_n; i++) {
        if (!amocpp_active) memcpy(&amocpp_tu_ex[i]->env, &amocpp_tu_saved[i], sizeof(jmp_buf));
#if AMOCPP_TRAMPOLINE
        else if (amocpp_tramp_ready) memcpy(&amocpp_tu_ex[i]->env, &amocpp_tramp_env, sizeof(jmp_buf));
#endif
        else memcpy(&amocpp_tu_ex[i]->env, &amocpp_active->env, sizeof(jmp_buf));
    }
}

static inline void amocpp_link(amocpp_guard* g) {
    if (!amocpp_active)
        for (int i = 0; i < amocpp_tu_n; i++) memcpy(&amocpp_tu_saved[i], &amocpp_tu_ex[i]->env, sizeof(jmp_buf));
    g->prev = NULL;
    g->next = amocpp_active;
    if (amocpp_active) amocpp_active->prev = g;
    amocpp_active = g;
}

static inline void amocpp_unlink(amocpp_guard* g) {
    if (g->prev) g->prev->next = g->next; else amocpp_active = g->next;
    if (g->next) g->next->prev = g->prev;
    g->next = g->prev = NULL;
}

static inline void amocpp_set_failure(const char* type, const char* msg) {
    const char* t = type && type[0] ? type : "Error";
    const char* m = msg ? msg : "";
    size_t n = strlen(t) + strlen(m) + 3;
    char* b = (char*) GC_MALLOC_ATOMIC(n);
    if (m[0]) snprintf(b, n, "%s: %s", t, m); else snprintf(b, n, "%s", t);
    amocpp_failure_text = b;
}

/* The exception in flight: whichever registered _am_ex is active. */
static inline void amocpp_take_exception(void) {
    for (int i = 0; i < amocpp_tu_n; i++) {
        AmalgameException* e = amocpp_tu_ex[i];
        if (e->active) {
            amocpp_set_failure(e->type, e->message);
            e->active = 0;
            return;
        }
    }
    amocpp_set_failure("Error", "");
}

/* 0 = returned (*out = result), 1 = threw, 2 = fault. The text of the
 * failure is in amocpp_failure_text. */
__attribute__((noinline)) static int amocpp_guard_call(AmalgameClosure* f, int arity, void* a, void* b, void** out) {
    amocpp_guard g;
    memset(&g, 0, sizeof g);
    g.fiber = amocpp_fiber_id();
#if AMOCPP_TRAMPOLINE
    amocpp_tramp_init();
#endif
    if (__builtin_setjmp(g.bjb)) goto failed;
    if (setjmp(g.env)) {
        /* no trampoline: the throw came straight here */
        g.how = 1;
        goto failed;
    }
    amocpp_link(&g);
    amocpp_rearm();
    {
        void* r = arity == 2 ? AmalgameClosure_call2(f, a, b) : AmalgameClosure_call1(f, a);
        if (out) *out = r;
    }
    amocpp_unlink(&g);
    amocpp_rearm();
    return 0;
failed:
    amocpp_unlink(&g);
    amocpp_rearm();
    if (g.how == 2) {
        amocpp_set_failure("Fault",
            g.sig == SIGSEGV ? "SIGSEGV: invalid memory access (a null object?)" :
            g.sig == SIGFPE  ? "SIGFPE: arithmetic error (an integer division by zero?)" :
                               "SIGBUS: bus error");
        return 2;
    }
    amocpp_take_exception();
    return 1;
}

static inline char* amocpp_failure(void) {
    return amocpp_failure_text ? amocpp_failure_text : (char*) "";
}

#ifndef _WIN32
/* Runs on the alternate signal stack. No allocation here: the guard
 * builds the message once back on its own stack. */
static void amocpp_on_fault(int sig, siginfo_t* si, void* uc) {
    (void) si; (void) uc;
    amocpp_guard* g = amocpp_innermost(amocpp_fiber_id());
    if (g) {
        amocpp_fault_count++;
        amocpp_deliver(g, 2, sig);   /* SA_NODEFER: the signal stays unblocked */
    }
    signal(sig, SIG_DFL);
    raise(sig);
}
#endif

/* Install the SIGSEGV / SIGFPE / SIGBUS handler once, on an alternate
 * stack. Outside a guard the signal keeps its default action. */
static inline void amocpp_install_fault_guard(void) {
#ifndef _WIN32
    if (amocpp_fault_installed) return;
    amocpp_fault_installed = 1;
    stack_t ss;
    size_t n = 65536;
    ss.ss_sp = malloc(n);
    ss.ss_size = n;
    ss.ss_flags = 0;
    if (ss.ss_sp) sigaltstack(&ss, NULL);
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_sigaction = amocpp_on_fault;
    sa.sa_flags = SA_SIGINFO | SA_NODEFER | SA_ONSTACK;
    sigemptyset(&sa.sa_mask);
    sigaction(SIGSEGV, &sa, NULL);
    sigaction(SIGFPE, &sa, NULL);
    sigaction(SIGBUS, &sa, NULL);
#endif
}

static inline int64_t amocpp_faults(void) { return (int64_t) amocpp_fault_count; }

/* SIGTERM / SIGINT: a handler that only raises a flag (Ocpp.TermRequested).
 * Up to v0.2.1 Csms installed it in place of net-http's, which stops the
 * accept loop and cancels every connection at once; since v0.2.2 Csms uses
 * Http1.DeferSignalStop instead (net-http >= 0.36.0), which keeps a single
 * handler for every net-http server of the process. Kept for code that
 * calls Ocpp.InstallTermHandler itself. */
__attribute__((weak)) volatile sig_atomic_t amocpp_term_flag;
#ifndef _WIN32
static void amocpp_on_term(int sig) { (void) sig; amocpp_term_flag = 1; }
#endif
static inline void amocpp_install_term_handler(void) {
#ifndef _WIN32
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = amocpp_on_term;
    sigemptyset(&sa.sa_mask);
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
#endif
}
static inline int amocpp_term_requested(void) { return amocpp_term_flag ? 1 : 0; }
static inline void amocpp_term_clear(void) { amocpp_term_flag = 0; }

/* Process resident set size in KiB (Linux; 0 elsewhere). */
static inline int64_t amocpp_rss_kib(void) {
#ifdef __linux__
    FILE* f = fopen("/proc/self/statm", "r");
    if (!f) return 0;
    long pages = 0, rss = 0;
    int n = fscanf(f, "%ld %ld", &pages, &rss);
    fclose(f);
    if (n != 2) return 0;
    return (int64_t) rss * (sysconf(_SC_PAGESIZE) / 1024);
#else
    return 0;
#endif
}

#endif
