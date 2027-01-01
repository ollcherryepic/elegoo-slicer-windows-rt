// Windows RT 8.1 compatibility layer for MSVC STL threading primitives.
//
// ElegooSlicer (and the prebuilt ARM32 dependencies linked into it) are built
// with Visual Studio 2022 17.10+ STL headers. Since VS 2022 17.10, std::mutex
// and std::condition_variable are constexpr-constructible: their constructors
// zero-initialise the storage and never call _Mtx_init_in_situ /
// _Cnd_init_in_situ. The functions that actually operate on that storage
// (_Mtx_lock, _Mtx_unlock, _Mtx_trylock, _Cnd_wait, ...) live in
// msvcp140.dll.
//
// Windows RT 8.1 has to ship the older ARM32 14.25 CRT: 14.26+ imports
// api-ms-win-core-heap-l2-1-0.dll, which only exists on Windows 10. The 14.25
// msvcp140.dll still expects the pre-17.10 vtable-initialised critical-section
// layout and dereferences the null vtable of a zero-initialised mutex on the
// first lock (crash inside mtx_do_lock).
//
// This translation unit provides the STL thread primitive entry points
// locally in ElegooSlicer.dll and implements them directly on the modern
// zero-initialised layout (inline SRWLOCK / CONDITION_VARIABLE), mirroring
// Microsoft's STL sources (stl/src/mutex.cpp, cond.cpp, xnotify.cpp and the
// timing helpers in sharedmutex.cpp). Defining the plain symbols satisfies
// references from /MT-built dependency libraries, and defining the matching
// __imp_ pointer symbols satisfies /MD dllimport references from our own
// objects, so no call in ElegooSlicer.dll reaches the legacy 14.25 layout.
//
// The struct layouts and field recipes must match the VS 2022 STL ABI for
// 32-bit Windows (stl/inc/__msvc_threads_core.hpp).

#include <windows.h>
#include <stddef.h>
#include <stdlib.h>

namespace {

enum {
    kMtxPlain     = 0x01,
    kMtxTry       = 0x02,
    kMtxTimed     = 0x04,
    kMtxRecursive = 0x100
};

enum {
    kThrdSuccess  = 0,
    kThrdNomem    = 1,
    kThrdTimedout = 2,
    kThrdBusy     = 3,
    kThrdError    = 4
};

// Matches _Mtx_internal_imp_t (48 bytes on 32-bit Windows): the legacy and
// modern layouts share the same offsets (type at 0, 36-byte critical-section
// storage at 4, thread id at 40, recursion count at 44).
struct ShimMtx {
    int type;
    void* cs_unused;
    void* cs_srw;
    unsigned char cs_padding[28];
    long thread_id;
    int count;
};

static_assert(offsetof(ShimMtx, cs_unused) == 4, "ShimMtx critical section offset");
static_assert(offsetof(ShimMtx, cs_srw) == 8, "ShimMtx SRWLOCK offset");
static_assert(offsetof(ShimMtx, thread_id) == 40, "ShimMtx thread id offset");
static_assert(offsetof(ShimMtx, count) == 44, "ShimMtx count offset");
static_assert(sizeof(ShimMtx) == 48, "ShimMtx size");

// Matches _Cnd_internal_imp_t (40 bytes on 32-bit Windows). The first word is
// the legacy vptr slot (always null in the modern layout); the inline Win32
// CONDITION_VARIABLE lives at offset 4 and is valid when zero-initialised.
struct ShimCnd {
    void* unused;
    void* win_cv;
    unsigned char padding[32];
};

static_assert(offsetof(ShimCnd, win_cv) == 4, "ShimCnd CONDITION_VARIABLE offset");
static_assert(sizeof(ShimCnd) == 40, "ShimCnd size");

struct ShimTimespec64 {
    long long tv_sec;
    long tv_nsec;
};

inline PSRWLOCK mtx_srw(ShimMtx* mtx) {
    return reinterpret_cast<PSRWLOCK>(&mtx->cs_srw);
}

inline PCONDITION_VARIABLE cnd_cv(ShimCnd* cnd) {
    return reinterpret_cast<PCONDITION_VARIABLE>(&cnd->win_cv);
}

void get_system_time(long long* sec, long* nsec) {
    FILETIME ft;
    GetSystemTimeAsFileTime(&ft);
    ULARGE_INTEGER u;
    u.LowPart  = ft.dwLowDateTime;
    u.HighPart = ft.dwHighDateTime;
    const unsigned long long epoch_1601_to_1970 = 116444736000000000ULL; // 100ns ticks
    unsigned long long ticks = u.QuadPart;
    if (ticks >= epoch_1601_to_1970) {
        ticks -= epoch_1601_to_1970;
        *sec  = static_cast<long long>(ticks / 10000000ULL);
        *nsec = static_cast<long>((ticks % 10000000ULL) * 100ULL);
    } else {
        *sec  = 0;
        *nsec = 0;
    }
}

unsigned int timespec_to_millis(const ShimTimespec64* target, long long now_sec, long now_nsec) {
    long long sec  = target->tv_sec - now_sec;
    long long nsec = static_cast<long long>(target->tv_nsec) - static_cast<long long>(now_nsec);
    if (sec < 0 || (sec == 0 && nsec <= 0)) {
        return 0;
    }
    long long millis = sec * 1000 + nsec / 1000000;
    if (millis < 0) {
        millis = 0;
    }
    if (millis > 0xFFFFFFFELL) {
        millis = 0xFFFFFFFELL;
    }
    return static_cast<unsigned int>(millis);
}

int mtx_do_lock(ShimMtx* mtx, const ShimTimespec64* target) {
    const long current_thread_id = static_cast<long>(GetCurrentThreadId());
    if ((mtx->type & ~kMtxRecursive) == kMtxPlain) {
        if (mtx->thread_id != current_thread_id) {
            AcquireSRWLockExclusive(mtx_srw(mtx));
            mtx->thread_id = current_thread_id;
        }
        ++mtx->count;
        return kThrdSuccess;
    }

    int res = WAIT_TIMEOUT;
    if (target == nullptr) {
        if (mtx->thread_id != current_thread_id) {
            AcquireSRWLockExclusive(mtx_srw(mtx));
        }
        res = WAIT_OBJECT_0;
    } else if (target->tv_sec < 0 || (target->tv_sec == 0 && target->tv_nsec <= 0)) {
        if (mtx->thread_id != current_thread_id) {
            if (TryAcquireSRWLockExclusive(mtx_srw(mtx)) != 0) {
                res = WAIT_OBJECT_0;
            }
        } else {
            res = WAIT_OBJECT_0;
        }
    } else {
        long long now_sec;
        long now_nsec;
        get_system_time(&now_sec, &now_nsec);
        while (now_sec < target->tv_sec || (now_sec == target->tv_sec && now_nsec < target->tv_nsec)) {
            if (mtx->thread_id == current_thread_id || TryAcquireSRWLockExclusive(mtx_srw(mtx)) != 0) {
                res = WAIT_OBJECT_0;
                break;
            }
            get_system_time(&now_sec, &now_nsec);
        }
    }

    if (res == WAIT_OBJECT_0) {
        if (1 < ++mtx->count) {
            if ((mtx->type & kMtxRecursive) != kMtxRecursive) {
                --mtx->count;
                res = WAIT_TIMEOUT;
            }
        } else {
            mtx->thread_id = current_thread_id;
        }
    }

    if (res == WAIT_OBJECT_0) {
        return kThrdSuccess;
    }
    if (target == nullptr || (target->tv_sec == 0 && target->tv_nsec == 0)) {
        return kThrdBusy;
    }
    return kThrdTimedout;
}

// Thread-exit notification registry (mirrors stl/src/xnotify.cpp).
struct AtThreadExitData {
    unsigned int thread_id;
    void* mtx;
    void* cnd;
    int* res;
};

const int kAtThreadExitItems = 20;

struct AtThreadExitBlock {
    AtThreadExitData data[kAtThreadExitItems];
    int num_used;
    AtThreadExitBlock* next;
};

AtThreadExitBlock g_at_thread_exit_data;
SRWLOCK g_at_thread_exit_lock = SRWLOCK_INIT;

} // namespace

extern "C" {

void __cdecl _Mtx_init_in_situ(ShimMtx* mtx, int type) {
    mtx->cs_unused = nullptr;
    mtx->cs_srw    = nullptr;
    mtx->thread_id = -1;
    mtx->type      = type;
    mtx->count     = 0;
}

void __cdecl _Mtx_destroy_in_situ(ShimMtx* mtx) {
    (void) mtx;
}

int __cdecl _Mtx_lock(ShimMtx* mtx) {
    return mtx_do_lock(mtx, nullptr);
}

int __cdecl _Mtx_trylock(ShimMtx* mtx) {
    ShimTimespec64 xt;
    xt.tv_sec  = 0;
    xt.tv_nsec = 0;
    return mtx_do_lock(mtx, &xt);
}

int __cdecl _Mtx_timedlock(ShimMtx* mtx, const ShimTimespec64* xt) {
    int res = mtx_do_lock(mtx, xt);
    return res == kThrdBusy ? kThrdTimedout : res;
}

int __cdecl _Mtx_unlock(ShimMtx* mtx) {
    if (--mtx->count == 0) {
        mtx->thread_id = -1;
        ReleaseSRWLockExclusive(mtx_srw(mtx));
    }
    return kThrdSuccess;
}

int __cdecl _Mtx_current_owns(ShimMtx* mtx) {
    return mtx->count != 0 && mtx->thread_id == static_cast<long>(GetCurrentThreadId());
}

void* __cdecl _Mtx_getconcrtcs(ShimMtx* mtx) {
    return &mtx->cs_unused;
}

void __cdecl _Mtx_clear_owner(ShimMtx* mtx) {
    mtx->thread_id = -1;
    --mtx->count;
}

void __cdecl _Mtx_reset_owner(ShimMtx* mtx) {
    mtx->thread_id = static_cast<long>(GetCurrentThreadId());
    ++mtx->count;
}

void __cdecl _Cnd_init_in_situ(ShimCnd* cnd) {
    cnd->unused = nullptr;
    cnd->win_cv = nullptr;
}

void __cdecl _Cnd_destroy_in_situ(ShimCnd* cnd) {
    (void) cnd;
}

int __cdecl _Cnd_wait(ShimCnd* cnd, ShimMtx* mtx) {
    _Mtx_clear_owner(mtx);
    if (!SleepConditionVariableSRW(cnd_cv(cnd), mtx_srw(mtx), INFINITE, 0)) {
        abort();
    }
    _Mtx_reset_owner(mtx);
    return kThrdSuccess;
}

int __cdecl _Cnd_timedwait(ShimCnd* cnd, ShimMtx* mtx, const ShimTimespec64* target) {
    int res = kThrdSuccess;
    if (target == nullptr) {
        _Mtx_clear_owner(mtx);
        if (!SleepConditionVariableSRW(cnd_cv(cnd), mtx_srw(mtx), INFINITE, 0)) {
            abort();
        }
        _Mtx_reset_owner(mtx);
    } else {
        long long now_sec;
        long now_nsec;
        get_system_time(&now_sec, &now_nsec);
        _Mtx_clear_owner(mtx);
        unsigned int millis = timespec_to_millis(target, now_sec, now_nsec);
        if (!SleepConditionVariableSRW(cnd_cv(cnd), mtx_srw(mtx), millis, 0)) {
            get_system_time(&now_sec, &now_nsec);
            if (timespec_to_millis(target, now_sec, now_nsec) == 0) {
                res = kThrdTimedout;
            }
        }
        _Mtx_reset_owner(mtx);
    }
    return res;
}

int __stdcall _Cnd_timedwait_for_unchecked(ShimCnd* cnd, ShimMtx* mtx, unsigned int target_ms) {
    int res = kThrdSuccess;
    _Mtx_clear_owner(mtx);
    if (!SleepConditionVariableSRW(cnd_cv(cnd), mtx_srw(mtx), target_ms, 0)) {
        res = kThrdTimedout;
    }
    _Mtx_reset_owner(mtx);
    return res;
}

int __cdecl _Cnd_signal(ShimCnd* cnd) {
    WakeConditionVariable(cnd_cv(cnd));
    return kThrdSuccess;
}

int __cdecl _Cnd_broadcast(ShimCnd* cnd) {
    WakeAllConditionVariable(cnd_cv(cnd));
    return kThrdSuccess;
}

void __cdecl _Cnd_register_at_thread_exit(ShimCnd* cnd, ShimMtx* mtx, int* p) {
    AtThreadExitBlock* block = &g_at_thread_exit_data;
    AcquireSRWLockExclusive(&g_at_thread_exit_lock);
    while (block != nullptr) {
        if (block->num_used == kAtThreadExitItems) {
            if (block->next == nullptr) {
                block->next = static_cast<AtThreadExitBlock*>(calloc(1, sizeof(AtThreadExitBlock)));
            }
            block = block->next;
        } else {
            for (int i = 0; i < kAtThreadExitItems; ++i) {
                if (block->data[i].mtx == nullptr) {
                    block->data[i].thread_id = GetCurrentThreadId();
                    block->data[i].mtx       = mtx;
                    block->data[i].cnd       = cnd;
                    block->data[i].res       = p;
                    ++block->num_used;
                    break;
                }
            }
            block = nullptr;
        }
    }
    ReleaseSRWLockExclusive(&g_at_thread_exit_lock);
}

void __cdecl _Cnd_unregister_at_thread_exit(ShimMtx* mtx) {
    AtThreadExitBlock* block = &g_at_thread_exit_data;
    AcquireSRWLockExclusive(&g_at_thread_exit_lock);
    while (block != nullptr) {
        for (int i = 0; block->num_used != 0 && i < kAtThreadExitItems; ++i) {
            if (block->data[i].mtx == mtx) {
                block->data[i].mtx = nullptr;
                --block->num_used;
            }
        }
        block = block->next;
    }
    ReleaseSRWLockExclusive(&g_at_thread_exit_lock);
}

void __cdecl _Cnd_do_broadcast_at_thread_exit() {
    AtThreadExitBlock* block = &g_at_thread_exit_data;
    const unsigned int current_thread_id = GetCurrentThreadId();
    AcquireSRWLockExclusive(&g_at_thread_exit_lock);
    while (block != nullptr) {
        for (int i = 0; block->num_used != 0 && i < kAtThreadExitItems; ++i) {
            if (block->data[i].mtx != nullptr && block->data[i].thread_id == current_thread_id) {
                if (block->data[i].res) {
                    *block->data[i].res = 1;
                }
                _Cnd_broadcast(static_cast<ShimCnd*>(block->data[i].cnd));
                _Mtx_unlock(static_cast<ShimMtx*>(block->data[i].mtx));
                block->data[i].mtx = nullptr;
                --block->num_used;
            }
        }
        block = block->next;
    }
    ReleaseSRWLockExclusive(&g_at_thread_exit_lock);
}

// Import-pointer symbols for /MD objects compiled with __declspec(dllimport)
// declarations of the STL thread primitives.
int (__cdecl* __imp__Mtx_lock)(ShimMtx*) = &_Mtx_lock;
int (__cdecl* __imp__Mtx_trylock)(ShimMtx*) = &_Mtx_trylock;
int (__cdecl* __imp__Mtx_timedlock)(ShimMtx*, const ShimTimespec64*) = &_Mtx_timedlock;
int (__cdecl* __imp__Mtx_unlock)(ShimMtx*) = &_Mtx_unlock;
int (__cdecl* __imp__Mtx_current_owns)(ShimMtx*) = &_Mtx_current_owns;
void* (__cdecl* __imp__Mtx_getconcrtcs)(ShimMtx*) = &_Mtx_getconcrtcs;
void (__cdecl* __imp__Mtx_clear_owner)(ShimMtx*) = &_Mtx_clear_owner;
void (__cdecl* __imp__Mtx_reset_owner)(ShimMtx*) = &_Mtx_reset_owner;
void (__cdecl* __imp__Mtx_init_in_situ)(ShimMtx*, int) = &_Mtx_init_in_situ;
void (__cdecl* __imp__Mtx_destroy_in_situ)(ShimMtx*) = &_Mtx_destroy_in_situ;
int (__cdecl* __imp__Cnd_wait)(ShimCnd*, ShimMtx*) = &_Cnd_wait;
int (__cdecl* __imp__Cnd_timedwait)(ShimCnd*, ShimMtx*, const ShimTimespec64*) = &_Cnd_timedwait;
int (__stdcall* __imp__Cnd_timedwait_for_unchecked)(ShimCnd*, ShimMtx*, unsigned int) = &_Cnd_timedwait_for_unchecked;
int (__cdecl* __imp__Cnd_signal)(ShimCnd*) = &_Cnd_signal;
int (__cdecl* __imp__Cnd_broadcast)(ShimCnd*) = &_Cnd_broadcast;
void (__cdecl* __imp__Cnd_register_at_thread_exit)(ShimCnd*, ShimMtx*, int*) = &_Cnd_register_at_thread_exit;
void (__cdecl* __imp__Cnd_unregister_at_thread_exit)(ShimMtx*) = &_Cnd_unregister_at_thread_exit;
void (__cdecl* __imp__Cnd_do_broadcast_at_thread_exit)() = &_Cnd_do_broadcast_at_thread_exit;
void (__cdecl* __imp__Cnd_init_in_situ)(ShimCnd*) = &_Cnd_init_in_situ;
void (__cdecl* __imp__Cnd_destroy_in_situ)(ShimCnd*) = &_Cnd_destroy_in_situ;

} // extern "C"
