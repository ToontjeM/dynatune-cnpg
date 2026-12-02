/*
 * fakehost.so -- LD_PRELOAD shim for the Dynatune on CloudNativePG demo.
 *
 * EPAS Dynatune sizes shared_buffers, work_mem, ... from the RAM of the machine it starts on. It reads that
 * from sysinfo(2) and /proc/meminfo. Inside a Kubernetes pod both report the RAM of the *node*, whatever the
 * pod's memory limit says, so every pod would be tuned for the same (large) machine.
 *
 * This shim makes both report DT_FAKE_MEM_MB instead. The cluster manifest sets that variable from the pod's own
 * memory limit (Downward API), so "the machine" Dynatune sees is the pod spec: change `resources.limits.memory`,
 * the pod is replaced, Postgres starts, Dynatune sizes itself for the new limit. If DT_FAKE_MEM_MB is unset the
 * shim does nothing.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/mman.h>
#include <sys/sysinfo.h>

static unsigned long long fake_kb(void) {
  const char *mb = getenv("DT_FAKE_MEM_MB");
  return (mb && *mb) ? strtoull(mb, NULL, 10) * 1024ULL : 0;
}

static int is_meminfo(const char *p) { return p && strcmp(p, "/proc/meminfo") == 0; }

/* an anonymous file that looks like /proc/meminfo for the faked machine */
static int meminfo_fd(unsigned long long kb) {
  int fd = memfd_create("meminfo", 0);
  if (fd < 0) return -1;
  char buf[1024];
  int n = snprintf(buf, sizeof buf,
    "MemTotal:       %12llu kB\nMemFree:        %12llu kB\nMemAvailable:   %12llu kB\nBuffers:        %12llu kB\n"
    "Cached:         %12llu kB\nSwapCached:     %12d kB\nActive:         %12llu kB\nInactive:       %12llu kB\n"
    "SwapTotal:      %12d kB\nSwapFree:       %12d kB\nDirty:          %12d kB\nShmem:          %12d kB\n"
    "HugePages_Total:%12d\nHugePages_Free: %12d\nHugepagesize:   %12d kB\n",
    kb, kb * 7 / 10, kb * 9 / 10, kb / 50, kb / 5, 0, kb * 15 / 100, kb / 10, 0, 0, 0, 0, 0, 0, 2048);
  if (write(fd, buf, n) != n) { close(fd); return -1; }
  lseek(fd, 0, SEEK_SET);
  return fd;
}

int sysinfo(struct sysinfo *si) {
  int (*real)(struct sysinfo *) = dlsym(RTLD_NEXT, "sysinfo");
  int rc = real(si);
  unsigned long long kb = fake_kb();
  if (rc == 0 && kb) {
    unsigned long long total = kb * 1024ULL;
    si->mem_unit = 1;
    si->totalram = total;
    si->freeram = total * 9 / 10;
    si->bufferram = total / 50;
    si->sharedram = 0;
  }
  return rc;
}

#define OPEN_LIKE(NAME, ...)                                                           \
  int NAME(const char *path, int flags, ...) {                                         \
    int (*real)(const char *, int, ...) = dlsym(RTLD_NEXT, #NAME);                     \
    va_list ap; va_start(ap, flags); mode_t m = va_arg(ap, mode_t); va_end(ap);        \
    unsigned long long kb = fake_kb();                                                 \
    if (kb && is_meminfo(path)) { int fd = meminfo_fd(kb); if (fd >= 0) return fd; }    \
    return real(path, flags, m);                                                       \
  }
OPEN_LIKE(open)
OPEN_LIKE(open64)

#define OPENAT_LIKE(NAME)                                                              \
  int NAME(int dirfd, const char *path, int flags, ...) {                              \
    int (*real)(int, const char *, int, ...) = dlsym(RTLD_NEXT, #NAME);               \
    va_list ap; va_start(ap, flags); mode_t m = va_arg(ap, mode_t); va_end(ap);        \
    unsigned long long kb = fake_kb();                                                 \
    if (kb && is_meminfo(path)) { int fd = meminfo_fd(kb); if (fd >= 0) return fd; }    \
    return real(dirfd, path, flags, m);                                                \
  }
OPENAT_LIKE(openat)
OPENAT_LIKE(openat64)

#define FOPEN_LIKE(NAME)                                                               \
  FILE *NAME(const char *path, const char *mode) {                                     \
    FILE *(*real)(const char *, const char *) = dlsym(RTLD_NEXT, #NAME);              \
    unsigned long long kb = fake_kb();                                                 \
    if (kb && is_meminfo(path)) { int fd = meminfo_fd(kb); if (fd >= 0) return fdopen(fd, "r"); } \
    return real(path, mode);                                                           \
  }
FOPEN_LIKE(fopen)
FOPEN_LIKE(fopen64)
