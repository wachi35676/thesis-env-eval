/* UFA T1 hook for skruzd: an in process hook inside SHELUFA.DLL.
 *
 * The working copy of skruzd.exe imports this DLL instead of SHELL32.DLL (hook/apply.py
 * changes the import name, nothing else in the code). The three shell functions the exe
 * uses are forwarded to the real SHELL32. Without UFA_HOOK_PORT in the environment the DLL
 * does nothing else, so the working copy then plays as shipped.
 *
 * With it the hook gives: a virtual clock (the CS and CEL timers follow it), lockstep at
 * MainApp::PreProcessFrame, key input through the game's own iKeyboardDriver, state read
 * through the game's own CEL calls, a hidden window and no sound. Two more changes keep runs
 * repeatable and stop a shipped crash: rand streams per ant, and zeroed allocation in pfmove.
 * Rendering stays on. The exe is the 2006
 * mingw gcc 3.4 build. Its symbol table gives every address used here, and the vtable
 * offsets are the ones its -O0 code uses at the matching source lines (see ADAPTER.md).
 */
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <windows.h>
#include <tlhelp32.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

typedef void *ptr;

/* ---- addresses in skruzd.exe (from its symbol table) ---- */
#define A_PREPROCESS   0x0040596au  /* MainApp::PreProcessFrame() */
#define A_WEAPON       0x0040baaeu  /* BehaviourPlayer::Weapon() */
#define A_CREATEMUSIC  0x004057e8u  /* MainApp::CreateMusic() */
#define A_OBJREG       0x004c4a88u  /* csApplicationFramework::GetObjectRegistry() */
#define A_Q_COLLIDE    0x0048f6dcu  /* csQueryRegistry<iCollideSystem>(iObjectRegistry*) */
#define A_Q_PROPS      0x004905e0u  /* celQueryPropertyClassEntity<iPcProperties> */
#define A_Q_LINMOVE    0x0049067cu  /* celQueryPropertyClassEntity<iPcLinearMovement> */
#define A_Q_MESH       0x004906b0u  /* celQueryPropertyClassEntity<iPcMesh> */
#define A_Q_CAMERA     0x0049074cu  /* celQueryPropertyClassEntity<iPcCamera> */
#define A_Q_ACTORMOVE  0x004905acu  /* celQueryPropertyClassEntity<iPcActorMove> */
#define A_TRACEBEAM    0x00417850u  /* csColliderHelper::TraceBeam(cdsys,sector,start,end,bool) */

/* ---- MainApp fields ---- */
#define F_VC      0x44  /* csRef<iVirtualClock> vc, app.h line 49 */
#define F_KBD     0x48
#define F_PL      0x4c
#define F_LEVEL   0x54
#define F_PLAYER  0x58

/* ---- vtable byte offsets ---- */
#define V_DECREF        0x0c  /* iBase: slots 0 and 1 are the destructors */
#define V_ENT_NAME      0x24  /* iCelEntity::GetName */
#define V_ENT_ID        0x2c  /* iCelEntity::GetID */
#define V_PL_COUNT      0x68  /* iCelPlLayer::GetEntityCount */
#define V_PL_BYINDEX    0x6c  /* iCelPlLayer::GetEntityByIndex */
#define V_PL_FIND       0x70  /* iCelPlLayer::FindEntity */
#define V_PROP_SETLONG  0x2c  /* iPcProperties::SetProperty(const char*, long) */
#define V_PROP_INDEX    0x4c  /* iPcProperties::GetPropertyIndex */
#define V_PROP_LONG     0x7c  /* iPcProperties::GetPropertyLong */
#define V_LM_LASTFULL   0x74  /* iPcLinearMovement::GetLastFullPosition */
#define V_LM_SETFULL    0x68  /* iPcLinearMovement::SetFullPosition (bplayer.cpp line 140) */
#define V_AM_SETROT     0x7c  /* iPcActorMove::SetRotationSpeed (bplayer.cpp line 125) */
#define V_MESH_GET      0x30  /* iPcMesh::GetMesh */
#define V_MESH_VISIBLE  0x4c  /* iPcMesh::IsVisible */
#define V_KBD_DOKEY     0x24  /* iKeyboardDriver::DoKey */
#define V_VC_CURRENT    0x30  /* iVirtualClock::GetCurrentTicks, vtable index 12 in the stabs */

#define VF(o,off,T) ((T)((*(void***)(o))[(off)/4]))
#define FIELD(o,off) (*(ptr*)((char*)(o)+(off)))

/* gcc 3.4 returns csPtr and structs through a hidden pointer and pops it with ret 4. */
static void sret_call(uint32_t fn, void **argv, int n){
    __asm__ volatile(
        "movl %%esp,%%edi\n\t"
        "1:\n\t"
        "pushl -4(%%esi,%%ecx,4)\n\t"
        "loop 1b\n\t"
        "call *%%ebx\n\t"
        "movl %%edi,%%esp\n\t"
        : "+c"(n) : "b"(fn), "S"(argv)
        : "eax","edx","edi","memory","cc");
}
static ptr q1(uint32_t fn, ptr arg){
    ptr r=NULL; void *a[2]; a[0]=&r; a[1]=arg; sret_call(fn,a,2); return r;
}
static void decref(ptr o){ if(o) VF(o,V_DECREF,void(*)(ptr))(o); }
/* iPcMesh derives from iBase virtually: its vtable holds the base offset 0x28 bytes before the address
 * point, exactly as csRef<iPcMesh>::~csRef in the exe reads it. */
static void decref_mesh(ptr o){ if(o){ ptr b=(char*)o+*(int*)((char*)*(void**)o-0x28); VF(b,V_DECREF,void(*)(ptr))(b); } }

/* ---- log ---- */
static char g_log[300];
static void logf_(const char *fmt,...){
    va_list a; FILE *f; if(!g_log[0]) return; f=fopen(g_log,"a"); if(!f) return;
    va_start(a,fmt); vfprintf(f,fmt,a); va_end(a); fclose(f);
}
static void log_addr(const char *tag,DWORD a);

/* ---- virtual time ---- */
static volatile uint64_t g_vt_ms=0;
static uint64_t g_qpc_base=0;
static HANDLE g_main; static volatile uint64_t g_pulse; static int g_in_wait;
#define QPF 10000000ULL
static BOOL WINAPI hk_QPC(LARGE_INTEGER *c){ c->QuadPart=(LONGLONG)(g_qpc_base+g_vt_ms*(QPF/1000)); return TRUE; }
static BOOL WINAPI hk_QPF(LARGE_INTEGER *f){ f->QuadPart=(LONGLONG)QPF; return TRUE; }
static DWORD WINAPI hk_Tick(void){ return (DWORD)g_vt_ms; }
static void WINAPI hk_Sleep(DWORD ms){ (void)ms; }
static long __cdecl hk_time(long *t){ long v=1167609600L; if(t)*t=v; return v; }

/* ---- window: never shown, never takes focus ---- */
typedef HWND (WINAPI *F_CWA)(DWORD,LPCSTR,LPCSTR,DWORD,int,int,int,int,HWND,HMENU,HINSTANCE,LPVOID);
typedef HWND (WINAPI *F_CWW)(DWORD,LPCWSTR,LPCWSTR,DWORD,int,int,int,int,HWND,HMENU,HINSTANCE,LPVOID);
static F_CWA o_CWA; static F_CWW o_CWW;
static HWND WINAPI hk_CWA(DWORD ex,LPCSTR c,LPCSTR n,DWORD st,int x,int y,int w,int h,HWND p,HMENU m,HINSTANCE i,LPVOID l){
    return o_CWA(ex,c,n,st&~WS_VISIBLE,x,y,w,h,p,m,i,l); }
static HWND WINAPI hk_CWW(DWORD ex,LPCWSTR c,LPCWSTR n,DWORD st,int x,int y,int w,int h,HWND p,HMENU m,HINSTANCE i,LPVOID l){
    return o_CWW(ex,c,n,st&~WS_VISIBLE,x,y,w,h,p,m,i,l); }
static BOOL WINAPI hk_Show(HWND h,int c){ (void)h;(void)c; return FALSE; }
static BOOL WINAPI hk_Update(HWND h){ (void)h; return TRUE; }
static BOOL WINAPI hk_Pos(HWND h,HWND a,int x,int y,int cx,int cy,UINT f){ (void)h;(void)a;(void)x;(void)y;(void)cx;(void)cy;(void)f; return TRUE; }
static HWND WINAPI hk_Active(HWND h){ return h; }
static BOOL WINAPI hk_Fg(HWND h){ (void)h; return TRUE; }
static HWND WINAPI hk_Focus(HWND h){ return h; }
static int  WINAPI hk_ShowCursor(BOOL b){ (void)b; return 0; }
static BOOL WINAPI hk_SetCursorPos(int x,int y){ (void)x;(void)y; return TRUE; }
static BOOL WINAPI hk_Clip(const RECT *r){ (void)r; return TRUE; }
static int  WINAPI hk_Msg(HWND h,LPCSTR t,LPCSTR c,UINT u){ (void)h;(void)u; logf_("MessageBox: %s / %s\n",c?c:"",t?t:""); return IDOK; }

/* ---- the game's stdout carries who took a life ---- */
static char g_hit_name[16]; static int g_hit_id=-1; static int g_hit_seq=0;
static int ant_ord(unsigned id);
static int __cdecl hk_printf(const char *fmt,...){
    if(fmt&&!strncmp(fmt,"\nNAME:",6)){
        va_list a; const char *s; va_start(a,fmt); s=va_arg(a,const char*); g_hit_id=va_arg(a,int); va_end(a);
        if(s&&!strcmp(s,"bad2")) g_hit_id=ant_ord((unsigned)g_hit_id); else g_hit_id=-1;
        strncpy(g_hit_name,s?s:"?",15); g_hit_name[15]=0; g_hit_seq++;
    }
    return 0;
}

/* ---- screenshot, read just before the swap ---- */
static char g_shot[300]; static int g_w=640,g_h=480;
typedef BOOL (WINAPI *F_Swap)(HDC);
static F_Swap o_Swap;
typedef void (WINAPI *F_RP)(int,int,int,int,unsigned,unsigned,void*);
static BOOL WINAPI hk_Swap(HDC dc){
    if(g_shot[0]){
        HMODULE gl=GetModuleHandleA("opengl32.dll");
        F_RP rp=gl?(F_RP)(void*)GetProcAddress(gl,"glReadPixels"):NULL;
        BYTE *px=malloc(g_w*g_h*3); FILE *f=fopen(g_shot,"wb");
        if(rp&&px&&f){
            int y; rp(0,0,g_w,g_h,0x1907/*RGB*/,0x1401/*UBYTE*/,px);
            fprintf(f,"P6 %d %d 255\n",g_w,g_h);
            for(y=g_h-1;y>=0;y--) fwrite(px+y*g_w*3,3,g_w,f);
        }
        if(f) fclose(f);
        free(px); g_shot[0]=0;
    }
    return o_Swap(dc);
}

/* ---- any orderly exit names itself in the log ---- */
static void log_addr(const char *tag,DWORD a);
static void note_exit(const char *what,unsigned code){
    DWORD *bp=(DWORD*)__builtin_frame_address(0); int i;
    logf_("EXIT via %s code %u frame %llu\n",what,code,(unsigned long long)0);
    for(i=0;i<10&&bp&&!IsBadReadPtr(bp,8);i++){ log_addr(" ret",bp[1]); bp=(DWORD*)bp[0]; }
}
static void __cdecl hk_exit(int c){ note_exit("exit",(unsigned)c); ExitProcess((UINT)c); }
static void __cdecl hk_uexit(int c){ note_exit("_exit",(unsigned)c); ExitProcess((UINT)c); }
static void __cdecl hk_abort(void){ note_exit("abort",0); ExitProcess(134); }

/* ---- rand ----
 * CEL fires timers that fall on one frame in an order that follows heap addresses, and
 * Windows randomises those per process. The ants share rand(), so that order swaps their
 * draws between runs. Each ant therefore draws from its own stream and every other call
 * site from one of its own, with msvcrt's generator and range, so no draw depends on the
 * order. The distribution the game asks for (rand()%20, rand()%4) is unchanged. */
#define A_RAND_ANT 0x00408a6bu    /* the one rand() call in BehaviourBad::SendMessage */
#define V_PC_ENTITY 0x2c          /* iCelPropertyClass::GetEntity */
static FILE *g_tr=NULL; static uint64_t g_frame; static unsigned g_seed_u=1;
#define NSTREAM 4096
static unsigned g_stream[NSTREAM]; static BYTE g_stream_on[NSTREAM];
static unsigned streamed(unsigned key){
    unsigned i=(key*2654435761u)>>20, x;
    while(g_stream_on[i]==1&&g_stream[i]==0) i=(i+1)&(NSTREAM-1);   /* state 0 is never left in use */
    if(!g_stream_on[i]){ g_stream_on[i]=1; g_stream[i]=(key^0x5bd1e995u)*16807u+g_seed_u*2531011u+1u; }
    x=g_stream[i]=g_stream[i]*214013u+2531011u; if(!x) g_stream[i]=1;
    return (x>>16)&0x7fff;
}
/* CEL entity ids also count the short lived acid entities, whose creation order within a
 * frame is what is being removed here, so ants are named by arrival order instead: new ants
 * come seconds apart and the first look at one always precedes anything that could tie. */
static unsigned short g_ant_ord[65536]; static int g_ants_seen=0;
static int ant_ord(unsigned id){
    unsigned short *o=&g_ant_ord[id&65535];
    if(!*o) *o=(unsigned short)++g_ants_seen;
    return *o;
}
static int __cdecl hk_rand(void){
    uint32_t ra=(uint32_t)(uintptr_t)__builtin_return_address(0); unsigned key; int r;
    if(ra==A_RAND_ANT){
        void **fp=(void**)__builtin_frame_address(1);      /* this, msg, pc: the -O0 frame of the caller */
        ptr pc=fp[4]; ptr e=VF(pc,V_PC_ENTITY,ptr(*)(ptr))(pc);
        key=0x10000u+(unsigned)ant_ord(VF(e,V_ENT_ID,unsigned(*)(ptr))(e));
    } else key=(ra<0x00600000u)?ra:1u;
    r=(int)streamed(key);
    if(g_tr){ (void)fprintf(g_tr,"%llu %p %u %d\n",(unsigned long long)g_frame,(void*)(uintptr_t)ra,key,r); fflush(g_tr); }
    return r;
}

/* ---- zeroed allocation in the CEL movement plugin ----
 * celPcLinearMovement leaves its collider shift unset until InitCD, and the game never calls
 * InitCD on an acid blob. The shift is then whatever the heap held. When that is a NaN the
 * mesh gets a NaN position and the frustvis kd tree stops the process with exit(-1), which
 * is the shipped game's crash. Zeroed memory gives the shift the value it has on every
 * entity with no collider, and removes a run to run difference. */
typedef void *(__cdecl *F_new)(unsigned);
static F_new o_new,o_newa;
static void *__cdecl hk_new(unsigned n){ void *p=o_new(n); if(p) memset(p,0,n); return p; }
static void *__cdecl hk_newa(unsigned n){ void *p=o_newa(n); if(p) memset(p,0,n); return p; }
static void *inline_hook(uint32_t at,void *to,int n);
static void hook_pfmove(HMODULE m){
    static const BYTE pre[6]={0x55,0x89,0xe5,0x8d,0x45,0xf4};
    BYTE *b=(BYTE*)m;
    if(o_new) return;
    if(memcmp(b+0x62a70,pre,6)||memcmp(b+0x62ba0,pre,6)){ logf_("pfmove bytes differ\n"); ExitProcess(7); }
    o_new=(F_new)inline_hook((uint32_t)(uintptr_t)(b+0x62a70),(void*)hk_new,6);
    o_newa=(F_new)inline_hook((uint32_t)(uintptr_t)(b+0x62ba0),(void*)hk_newa,6);
    logf_("pfmove allocator zeroed\n");
}

/* ---- import patching: every loaded game module ---- */
typedef HMODULE (WINAPI *F_LLA)(LPCSTR);
typedef HMODULE (WINAPI *F_LLX)(LPCSTR,HANDLE,DWORD);
static F_LLA o_LLA; static F_LLX o_LLX;
static HMODULE WINAPI hk_LLA(LPCSTR n);
static HMODULE WINAPI hk_LLX(LPCSTR n,HANDLE h,DWORD f);
typedef struct { const char *fn; void *rep; void **orig; int sound_too; } Patch;
static Patch g_tab[]={
    {"QueryPerformanceCounter",hk_QPC,NULL,1},{"QueryPerformanceFrequency",hk_QPF,NULL,1},
    {"GetTickCount",hk_Tick,NULL,1},{"timeGetTime",hk_Tick,NULL,1},{"time",hk_time,NULL,1},
    {"Sleep",hk_Sleep,NULL,0},
    {"CreateWindowExA",hk_CWA,(void**)&o_CWA,0},{"CreateWindowExW",hk_CWW,(void**)&o_CWW,0},
    {"ShowWindow",hk_Show,NULL,0},{"UpdateWindow",hk_Update,NULL,0},{"SetWindowPos",hk_Pos,NULL,0},
    {"SetActiveWindow",hk_Active,NULL,0},{"SetForegroundWindow",hk_Fg,NULL,0},{"SetFocus",hk_Focus,NULL,0},
    {"ShowCursor",hk_ShowCursor,NULL,0},{"SetCursorPos",hk_SetCursorPos,NULL,0},{"ClipCursor",hk_Clip,NULL,0},
    {"MessageBoxA",hk_Msg,NULL,0},{"SwapBuffers",hk_Swap,(void**)&o_Swap,0},
    {"LoadLibraryA",hk_LLA,(void**)&o_LLA,0},{"LoadLibraryExA",hk_LLX,(void**)&o_LLX,0},
    {"printf",hk_printf,NULL,0},
    {"rand",hk_rand,NULL,0},
    {"exit",hk_exit,NULL,0},{"_exit",hk_uexit,NULL,0},{"abort",hk_abort,NULL,0},
    {NULL,NULL,NULL,0}};
static void patch_module(HMODULE mod,int sound){
    BYTE *b=(BYTE*)mod; IMAGE_DOS_HEADER *d=(void*)b; IMAGE_NT_HEADERS *nt=(void*)(b+d->e_lfanew);
    IMAGE_DATA_DIRECTORY dir=nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
    IMAGE_IMPORT_DESCRIPTOR *im;
    if(!dir.VirtualAddress) return;
    for(im=(void*)(b+dir.VirtualAddress);im->Name;im++){
        IMAGE_THUNK_DATA *o=(void*)(b+(im->OriginalFirstThunk?im->OriginalFirstThunk:im->FirstThunk));
        IMAGE_THUNK_DATA *f=(void*)(b+im->FirstThunk);
        for(;o->u1.AddressOfData;o++,f++){
            IMAGE_IMPORT_BY_NAME *nm; Patch *p;
            if(o->u1.Ordinal&IMAGE_ORDINAL_FLAG) continue;
            nm=(void*)(b+o->u1.AddressOfData);
            for(p=g_tab;p->fn;p++){
                DWORD old;
                if(strcmp((char*)nm->Name,p->fn)) continue;
                if(sound&&!p->sound_too) continue;
                if(p->orig&&!*p->orig) *p->orig=(void*)(uintptr_t)f->u1.Function;
                VirtualProtect(&f->u1.Function,4,PAGE_READWRITE,&old);
                f->u1.Function=(DWORD)(uintptr_t)p->rep;
                VirtualProtect(&f->u1.Function,4,old,&old);
            }
        }
    }
}
static void after_load(HMODULE m,const char *n){
    const char *s=n?strrchr(n,'\\'):NULL; const char *t=n?strrchr(n,'/'):NULL;
    if(t>s) s=t;
    s=s?s+1:n;
    if(!m||!s) return;
    {   /* game folder only: patching system DLLs would recurse through their forwarders */
        char mp[MAX_PATH],ep[MAX_PATH]; char *q;
        if(!GetModuleFileNameA(m,mp,sizeof mp)||!GetModuleFileNameA(NULL,ep,sizeof ep)) return;
        q=strrchr(ep,'\\'); if(q) q[1]=0;
        if(_strnicmp(mp,ep,strlen(ep))) return;
    }
    if(!_strnicmp(s,"sndsys",6)) patch_module(m,1); else patch_module(m,0);
    if(!_strnicmp(s,"pfmove",6)) hook_pfmove(m);
}
static HMODULE WINAPI hk_LLA(LPCSTR n){ HMODULE m=o_LLA(n); after_load(m,n); return m; }
static HMODULE WINAPI hk_LLX(LPCSTR n,HANDLE h,DWORD f){ HMODULE m=o_LLX(n,h,f); after_load(m,n); return m; }

/* ---- inline hook ---- */
static void *inline_hook(uint32_t at,void *to,int n){
    BYTE *t=(BYTE*)(uintptr_t)at; BYTE *tr=VirtualAlloc(NULL,32,MEM_COMMIT|MEM_RESERVE,PAGE_EXECUTE_READWRITE); DWORD old;
    memcpy(tr,t,n); tr[n]=0xE9; *(int32_t*)(tr+n+1)=(int32_t)((t+n)-(tr+n+5));
    VirtualProtect(t,n,PAGE_EXECUTE_READWRITE,&old);
    t[0]=0xE9; *(int32_t*)(t+1)=(int32_t)((BYTE*)to-(t+5));
    VirtualProtect(t,n,old,&old);
    FlushInstructionCache(GetCurrentProcess(),t,n);
    return tr;
}

/* ---- deterministic heap for the game thread (contract 1.1 pass) ----
 * Windows places heap blocks at addresses that differ per process, and the game and the engine
 * keep some sets and hashes keyed on pointers, so their iteration order, and with it the order of
 * some updates, can differ between two identical runs. msvcrt's malloc, free, realloc, calloc and
 * _msize are hooked so that blocks the GAME THREAD allocates come from one region reserved at a
 * fixed address, carved in a fixed order. Other threads, and blocks from before the hook, keep
 * the shipped heap. Only addresses change, never sizes, contents or the order of calls.
 * Off unless UFA_HOOK_DETHEAP=1: it installs cleanly but did not remove the step 289 divergence,
 * so it is kept only as a record of what was tried (ADAPTER.md, Contract 1.1 pass). */
#define DH_SIZE   0x20000000u          /* 512 MB reserved, committed on demand */
static const uint32_t dh_bases[4]={0x10000000u,0x50000000u,0x58000000u,0x60000000u};
#define DH_CHUNK  0x00100000u
#define DH_HDR    16u
#define DH_NCLASS 29
typedef void *(__cdecl *F_malloc)(size_t); typedef void (__cdecl *F_free)(void*);
typedef void *(__cdecl *F_realloc)(void*,size_t); typedef void *(__cdecl *F_calloc)(size_t,size_t);
typedef size_t (__cdecl *F_msize)(void*);
static F_malloc dh_omalloc; static F_free dh_ofree; static F_realloc dh_orealloc; static F_calloc dh_ocalloc; static F_msize dh_omsize;
static BYTE *dh_base=NULL; static uint32_t dh_top=0, dh_commit=0; static DWORD dh_tid=0;
static void *dh_free_list[DH_NCLASS]; static volatile LONG dh_lock=0;
static void dh_enter(void){ while(InterlockedExchange(&dh_lock,1)) SwitchToThread(); }
static void dh_leave(void){ InterlockedExchange(&dh_lock,0); }
static int dh_mine(const void *p){ return dh_base&&(const BYTE*)p>=dh_base&&(const BYTE*)p<dh_base+DH_SIZE; }
static int dh_class(size_t n){ int c=5; while(c<DH_NCLASS-1&&((size_t)1<<c)<n+DH_HDR) c++; return c; }
static void *dh_alloc(size_t n){
    int c; uint32_t sz; BYTE *b;
    c=dh_class(n); sz=1u<<c;
    if((size_t)sz<n+DH_HDR) return NULL;
    dh_enter();
    if(dh_free_list[c]){ b=dh_free_list[c]; dh_free_list[c]=*(void**)(b+DH_HDR); }
    else{
        if(dh_top+sz>DH_SIZE){ dh_leave(); return NULL; }
        while(dh_top+sz>dh_commit){
            if(!VirtualAlloc(dh_base+dh_commit,DH_CHUNK,MEM_COMMIT,PAGE_READWRITE)){ dh_leave(); return NULL; }
            dh_commit+=DH_CHUNK;
        }
        b=dh_base+dh_top; dh_top+=sz;
    }
    ((uint32_t*)b)[0]=(uint32_t)c; ((uint32_t*)b)[1]=(uint32_t)n;
    dh_leave();
    return b+DH_HDR;
}
static void dh_release(void *p){
    BYTE *b=(BYTE*)p-DH_HDR; int c=(int)((uint32_t*)b)[0];
    dh_enter(); *(void**)(b+DH_HDR)=dh_free_list[c]; dh_free_list[c]=b; dh_leave();
}
static void *__cdecl dh_malloc(size_t n){
    if(GetCurrentThreadId()==dh_tid){ void *p=dh_alloc(n?n:1); if(p) return p; }
    return dh_omalloc(n);
}
static void *__cdecl dh_calloc(size_t a,size_t n){
    if(GetCurrentThreadId()==dh_tid&&(!a||n<=0x08000000u/a)){ size_t t=a*n; void *p=dh_alloc(t?t:1); if(p){ memset(p,0,t); return p; } }
    return dh_ocalloc(a,n);
}
static void __cdecl dh_freef(void *p){ if(!p) return; if(dh_mine(p)) dh_release(p); else dh_ofree(p); }
static size_t __cdecl dh_msizef(void *p){ if(dh_mine(p)) return ((uint32_t*)((BYTE*)p-DH_HDR))[1]; return dh_omsize(p); }
static void *__cdecl dh_reallocf(void *p,size_t n){
    void *q; size_t old; uint32_t *h;
    if(!p) return dh_malloc(n);
    if(!dh_mine(p)) return dh_orealloc(p,n);
    if(!n){ dh_release(p); return NULL; }
    h=(uint32_t*)((BYTE*)p-DH_HDR); old=h[1];
    if(dh_class(n)==(int)h[0]&&((size_t)1<<h[0])>=n+DH_HDR){ h[1]=(uint32_t)n; return p; }
    q=dh_alloc(n); if(!q) q=dh_omalloc(n);
    if(!q) return NULL;
    memcpy(q,p,old<n?old:n); dh_release(p); return q;
}
static void detheap_install(void){
    static const BYTE hot[5]={0x8b,0xff,0x55,0x8b,0xec};
    HMODULE m=GetModuleHandleA("msvcrt.dll"); const char *nm[5]={"malloc","free","realloc","calloc","_msize"};
    void *fn[5]; void *rep[5]; void *orig[5]; int i, len[5];
    rep[0]=(void*)dh_malloc; rep[1]=(void*)dh_freef; rep[2]=(void*)dh_reallocf; rep[3]=(void*)dh_calloc; rep[4]=(void*)dh_msizef;
    if(!m){ logf_("detheap: no msvcrt\n"); return; }
    for(i=0;i<5;i++){
        fn[i]=(void*)GetProcAddress(m,nm[i]);
        len[i]=0;
        if(fn[i]&&!memcmp(fn[i],hot,5)) len[i]=5;                         /* mov edi,edi; push ebp; mov ebp,esp */
        else if(fn[i]&&((BYTE*)fn[i])[0]==0x6a&&((BYTE*)fn[i])[2]==0x68) len[i]=7;  /* push imm8; push imm32 (SEH frame) */
        if(!len[i]){
            BYTE *b=(BYTE*)fn[i];
            logf_("detheap: %s prologue %02x %02x %02x %02x %02x differs, heap left as shipped\n",nm[i],b?b[0]:0,b?b[1]:0,b?b[2]:0,b?b[3]:0,b?b[4]:0);
            return;
        }
    }
    for(i=0;i<4&&!dh_base;i++){
        dh_base=VirtualAlloc((void*)(uintptr_t)dh_bases[i],DH_SIZE,MEM_RESERVE,PAGE_READWRITE);
        if(dh_base&&dh_base!=(BYTE*)(uintptr_t)dh_bases[i]){ VirtualFree(dh_base,0,MEM_RELEASE); dh_base=NULL; }
    }
    if(!dh_base){ logf_("detheap: every region busy, heap left as shipped\n"); return; }
    dh_tid=GetCurrentThreadId();
    for(i=0;i<5;i++) orig[i]=inline_hook((uint32_t)(uintptr_t)fn[i],rep[i],len[i]);
    dh_omalloc=(F_malloc)orig[0]; dh_ofree=(F_free)orig[1]; dh_orealloc=(F_realloc)orig[2];
    dh_ocalloc=(F_calloc)orig[3]; dh_omsize=(F_msize)orig[4];
    logf_("detheap: game thread heap at %08x\n",(unsigned)(uintptr_t)dh_base);
}

/* ---- socket ---- */
static SOCKET g_ls=INVALID_SOCKET,g_s=INVALID_SOCKET;
static void net_listen(void){
    WSADATA w; struct sockaddr_in a; const char *pt=getenv("UFA_HOOK_PORT"); int one=1;
    WSAStartup(MAKEWORD(2,2),&w);
    g_ls=socket(AF_INET,SOCK_STREAM,0);
    setsockopt(g_ls,SOL_SOCKET,SO_REUSEADDR,(char*)&one,sizeof one);
    memset(&a,0,sizeof a); a.sin_family=AF_INET; a.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    a.sin_port=htons((u_short)(pt?atoi(pt):41160));
    if(bind(g_ls,(struct sockaddr*)&a,sizeof a)||listen(g_ls,1)){ logf_("bind failed %d\n",WSAGetLastError()); ExitProcess(3); }
}
static char g_rb[8192]; static int g_rn=0;
static int recv_line(char *out,int cap){
    for(;;){
        char *nl=memchr(g_rb,'\n',g_rn);
        if(nl){
            int L=(int)(nl-g_rb); if(L>=cap)L=cap-1;
            memcpy(out,g_rb,L); out[L]=0;
            g_rn-=(int)(nl-g_rb)+1; memmove(g_rb,nl+1,g_rn); return L;
        }
        { int r=recv(g_s,g_rb+g_rn,(int)sizeof(g_rb)-g_rn,0); if(r<=0) return -1; g_rn+=r; }
    }
}
static const char *jfind(const char *b,const char *k){
    char key[32]; const char *p; snprintf(key,sizeof key,"\"%s\":",k); p=strstr(b,key);
    if(!p) return NULL;
    p+=strlen(key); while(*p==' ')p++; return p;
}
static int jint(const char *b,const char *k,int dflt){ const char *p=jfind(b,k); return p?atoi(p):dflt; }
static const char *jstr(const char *b,const char *k,char *o,int cap){
    const char *p=jfind(b,k); int i=0; o[0]=0;
    if(!p||*p!='"') return o;
    p++;
    while(*p&&*p!='"'&&i<cap-1){ if(*p=='\\'&&p[1])p++; o[i++]=*p++; }
    o[i]=0; return o;
}

/* ---- game state ---- */
static ptr g_app=NULL; static ptr g_cd=NULL;
static int g_frames_left=0; static int g_over=0;
static int g_shots=0;
static int g_phase=0;   /* 0 menu, 1 level loading, 2 lockstep */
static int g_seed=1; static int g_eye_q=0;

static long prop_long(ptr ent,const char *name,long dflt){
    ptr p; long v=dflt;
    if(!ent) return dflt;
    p=q1(A_Q_PROPS,ent);
    if(p){
        long i=VF(p,V_PROP_INDEX,long(*)(ptr,const char*))(p,name);
        if(i>=0) v=VF(p,V_PROP_LONG,long(*)(ptr,long))(p,i);
        decref(p);
    }
    return v;
}
typedef struct { float x,y,z; } V3;
static int lm_pos(ptr ent,V3 *v,float *yr,ptr *sec){
    ptr lm=q1(A_Q_LINMOVE,ent);
    if(!lm) return 0;
    VF(lm,V_LM_LASTFULL,void(*)(ptr,V3*,float*,ptr*))(lm,v,yr,sec);
    decref(lm); return 1;
}
static ptr ent_mesh(ptr ent,int *vis){
    ptr pm=q1(A_Q_MESH,ent),w=NULL;
    if(pm){
        if(vis) *vis=(VF(pm,V_MESH_VISIBLE,char(*)(ptr))(pm))?1:0;
        w=VF(pm,V_MESH_GET,ptr(*)(ptr))(pm);
        decref_mesh(pm);
    }
    return w;
}
typedef struct { BYTE tri[36]; float ix,iy,iz; ptr mesh; float sqd; ptr end_sector; } TraceRes;
/* 1 clear, 0 blocked, -1 unknown. The ray leaves the player's own box first. */
static int los_to(ptr sector,const V3 *eye,const V3 *t,ptr self_mesh,ptr *ant_mesh,int nant,ptr tmesh){
    TraceRes r; void *a[6]; V3 s=*eye,e=*t; float dx=e.x-s.x,dy=e.y-s.y,dz=e.z-s.z; float L2=dx*dx+dy*dy+dz*dz,L; int i;
    if(!g_cd||!sector) return -1;
    { float h=L2; L=h>0?1.f:0.f; { /* sqrt without libm */ float g=h>1?h/2:1; int k; for(k=0;k<12;k++) g=0.5f*(g+h/g); L=g; } }
    if(L<0.45f) return 1;
    s.x+=dx/L*0.4f; s.y+=dy/L*0.4f; s.z+=dz/L*0.4f;
    memset(&r,0,sizeof r);
    a[0]=&r; a[1]=g_cd; a[2]=sector; a[3]=&s; a[4]=&e; a[5]=(void*)1;
    sret_call(A_TRACEBEAM,a,6);
    if(!r.mesh||r.mesh==tmesh||r.mesh==self_mesh) return 1;
    if(r.sqd<0) return 1;
    for(i=0;i<nant;i++) if(ant_mesh[i]==r.mesh) return 1;
    return 0;
}

#define OUTCAP 65536
static char g_out[OUTCAP];
static void send_all(const char *p,int n){ while(n>0){ int r=send(g_s,p,n,0); if(r<=0){ logf_("send failed %d\n",WSAGetLastError()); ExitProcess(4); } p+=r;n-=r; } }
#define MAXA 64
/* a float that JSON can carry; the game can hold a non finite position on a dying entity */
static int g_nonfinite=0;
static float fin(float v,const char *what,int id){
    if(v==v&&v<1e30f&&v>-1e30f) return v;
    if(g_nonfinite++<8) logf_("non finite %s id=%d at frame %llu\n",what,id,(unsigned long long)g_frame);
    return 0.f;
}
static float g_look=0.f; static int g_look_left=0, g_look_n=0; static float g_look_done=0.f;
/* The rotation speed the game last set on the player's iPcActorMove: 1.75 rad/s from app.cpp line
   242 (set before the hook can see it), 0.1 while the flame burns (bplayer.cpp line 125) and 1.75
   again when it ends (bweapon.cpp line 184). Read from a forwarding wrapper on the vtable slot. */
static float g_rot=1.75f; static ptr g_pl_am=NULL;
typedef void (*F_SETROT)(ptr,float);
static F_SETROT o_SetRot=NULL;
static void hk_SetRot(ptr self,float v){ if(self==g_pl_am) g_rot=v; o_SetRot(self,v); }
static void hook_setrot(ptr player){
    ptr am=q1(A_Q_ACTORMOVE,player); void **vt; DWORD old;
    if(!am) { logf_("no actormove on player\n"); return; }
    g_pl_am=am;   /* one reference kept for the process, never released */
    vt=*(void***)am;
    if(vt[V_AM_SETROT/4]==(void*)hk_SetRot) return;
    VirtualProtect(&vt[V_AM_SETROT/4],4,PAGE_EXECUTE_READWRITE,&old);
    o_SetRot=(F_SETROT)vt[V_AM_SETROT/4]; vt[V_AM_SETROT/4]=(void*)hk_SetRot;
    VirtualProtect(&vt[V_AM_SETROT/4],4,old,&old);
    logf_("SetRotationSpeed wrapped\n");
}
static void reply_state(void){
    int n=0,i,cnt,na=0,ns=0; ptr pl=FIELD(g_app,F_PL),player=FIELD(g_app,F_PLAYER),level=FIELD(g_app,F_LEVEL);
    V3 p={0,0,0},eye; float yr=0; ptr sec=NULL; ptr self_mesh=NULL;
    struct { int id; V3 v; int vis; ptr mesh; } ants[MAXA], sh[MAXA];
    if(player){ lm_pos(player,&p,&yr,&sec); self_mesh=ent_mesh(player,NULL); }
    n+=snprintf(g_out+n,OUTCAP-n,"{\"frame\":%llu,\"t\":%llu,\"p\":[%.4f,%.4f,%.4f],\"yr\":%.5f,\"lives\":%ld,\"score\":%ld,\"shots\":%d,\"hitseq\":%d,\"hitname\":\"%s\",\"hitid\":%d,\"over\":%d,",
        (unsigned long long)g_frame,(unsigned long long)g_vt_ms,p.x,p.y,p.z,yr,prop_long(player,"lives",-9),prop_long(level,"score",-1),g_shots,g_hit_seq,g_hit_name,g_hit_id,g_over);
    cnt=(int)VF(pl,V_PL_COUNT,size_t(*)(ptr))(pl);
    for(i=0;i<cnt;i++){
        ptr e=VF(pl,V_PL_BYINDEX,ptr(*)(ptr,size_t))(pl,(size_t)i);
        const char *nm; if(!e) continue;
        nm=VF(e,V_ENT_NAME,const char*(*)(ptr))(e);
        if(!nm) continue;
        if(!strcmp(nm,"bad2")&&na<MAXA){
            float y2; ptr s2; V3 v;
            if(lm_pos(e,&v,&y2,&s2)){
                ants[na].id=ant_ord(VF(e,V_ENT_ID,unsigned(*)(ptr))(e)); ants[na].v=v;
                ants[na].mesh=ent_mesh(e,&ants[na].vis); na++;
            }
        } else if(!strcmp(nm,"shoot")&&ns<MAXA){
            float y2; ptr s2; V3 v;
            if(lm_pos(e,&v,&y2,&s2)){ sh[ns].id=(int)VF(e,V_ENT_ID,unsigned(*)(ptr))(e); sh[ns].v=v; ns++; }
        }
    }
    {   /* list in arrival order: the entity list order is not stable across runs */
        int a,b;
        for(a=1;a<na;a++) for(b=a;b>0&&ants[b-1].id>ants[b].id;b--){ __typeof__(ants[0]) x=ants[b]; ants[b]=ants[b-1]; ants[b-1]=x; }
    }
    eye=p; eye.y+=(float)g_eye_q/1000.f;
    {   float rs=g_rot;
        {   ptr vc=FIELD(g_app,F_VC); unsigned vt=vc?VF(vc,V_VC_CURRENT,unsigned(*)(ptr))(vc):0u;
            n+=snprintf(g_out+n,OUTCAP-n,"\"vc\":%u,",vt);
        }
        n+=snprintf(g_out+n,OUTCAP-n,"\"rs\":%.4f,\"lk\":%.6f,",rs,g_look_done);
    }
    n+=snprintf(g_out+n,OUTCAP-n,"\"a\":[");
    {
        ptr ms[MAXA]; for(i=0;i<na;i++) ms[i]=ants[i].mesh;
        for(i=0;i<na;i++){
            int los=0;
            if(ants[i].vis){ V3 t=ants[i].v; t.y+=0.25f; los=los_to(sec,&eye,&t,self_mesh,ms,na,ants[i].mesh); }
            n+=snprintf(g_out+n,OUTCAP-n,"%s[%d,%.4f,%.4f,%.4f,%d,%d]",i?",":"",ants[i].id,fin(ants[i].v.x,"ant",ants[i].id),fin(ants[i].v.y,"ant",ants[i].id),fin(ants[i].v.z,"ant",ants[i].id),ants[i].vis,los);
        }
    }
    n+=snprintf(g_out+n,OUTCAP-n,"],\"s\":[");
    {   int first=1;
        for(i=0;i<ns;i++){
            V3 q=sh[i].v;
            if(!(q.x==q.x&&q.y==q.y&&q.z==q.z&&q.x<1e30f&&q.x>-1e30f&&q.y<1e30f&&q.y>-1e30f&&q.z<1e30f&&q.z>-1e30f)){ g_nonfinite++; continue; }
            n+=snprintf(g_out+n,OUTCAP-n,"%s[%d,%.4f,%.4f,%.4f]",first?"":",",sh[i].id,q.x,q.y,q.z); first=0;
        }
    }
    n+=snprintf(g_out+n,OUTCAP-n,"]}\n");
    send_all(g_out,n);
}

/* ---- keys ---- */
static unsigned g_held[8]; static int g_nheld=0;
static unsigned g_pu[8]; static int g_npu=0;
static unsigned g_turn=0; static int g_turn_left=0;   /* turn key, frames it stays down this step */
/* contract 1.1 look: the step's yaw change in the engine's sign (radians), spread evenly over the
   step's frames and never above the game's own rotation speed for that frame */
static void dokey(unsigned k,int down){
    ptr kb=FIELD(g_app,F_KBD);
    VF(kb,V_KBD_DOKEY,void(*)(ptr,unsigned,unsigned,int,int,int))(kb,k,k,down,0,0);
}
static const char *parse_list(const char *p,unsigned *out,int *n,int cap){
    *n=0;
    if(p&&*p=='['){ p++; while(*p&&*p!=']'&&*n<cap){ out[(*n)++]=(unsigned)strtoul(p,NULL,10); while(*p&&*p!=','&&*p!=']')p++; if(*p==',')p++; } }
    return p;
}
static void wait_command(void){
    char b[1024],s[300];
    if(g_s==INVALID_SOCKET){
        int one=1;
        g_s=accept(g_ls,NULL,NULL);
        if(g_s==INVALID_SOCKET) ExitProcess(5);
        setsockopt(g_s,IPPROTO_TCP,1/*NODELAY*/,(char*)&one,sizeof one);
        { DWORD ms=300000; setsockopt(g_s,SOL_SOCKET,SO_RCVTIMEO,(char*)&ms,sizeof ms); } /* an orphan exits */
    }
    for(;;){
        if(recv_line(b,sizeof b)<0){ logf_("recv ended %d, rn %d, over %d, frame %llu\n",WSAGetLastError(),g_rn,g_over,(unsigned long long)g_frame); ExitProcess(0); }
        jstr(b,"cmd",s,sizeof s);
        if(!strcmp(s,"state")){ reply_state(); continue; }
        if(!strcmp(s,"close")){ logf_("close\n"); ExitProcess(0); }
        if(!strcmp(s,"ray")){      /* calibration: is the game's own beam test blocked on a ray */
            float v[6]; const char *q=jfind(b,"r"); int k; V3 e,t; ptr pl_=FIELD(g_app,F_PLAYER); V3 pp; float y; ptr sec=NULL; int r;
            if(q&&*q=='[') q++;
            for(k=0;k<6&&q;k++){ v[k]=(float)atof(q); q=strchr(q,','); if(q) q++; }
            e.x=v[0];e.y=v[1];e.z=v[2];t.x=v[3];t.y=v[4];t.z=v[5];
            lm_pos(pl_,&pp,&y,&sec);
            r=los_to(sec,&e,&t,NULL,NULL,0,NULL);
            { char o[64]; int n=snprintf(o,sizeof o,"{\"los\":%d}\n",r); send_all(o,n); }
            continue;
        }
        if(g_over) continue;      /* the run is over, the body stays frozen until relaunch */
        if(!strcmp(s,"shot")){ jstr(b,"path",g_shot,sizeof g_shot); g_frames_left=1; g_look_left=0; return; }
        if(!strcmp(s,"step")){
            unsigned want[8],pr[8]; int nk,np,k;
            parse_list(jfind(b,"held"),want,&nk,8);
            for(k=0;k<g_nheld;k++){ int j,keep=0; for(j=0;j<nk;j++) if(want[j]==g_held[k]) keep=1; if(!keep) dokey(g_held[k],0); }
            for(k=0;k<nk;k++){ int j,had=0; for(j=0;j<g_nheld;j++) if(want[k]==g_held[j]) had=1; if(!had) dokey(want[k],1); }
            g_nheld=nk; memcpy(g_held,want,sizeof want);
            parse_list(jfind(b,"press"),pr,&np,8);
            for(k=0;k<np;k++){ dokey(pr[k],1); if(g_npu<8) g_pu[g_npu++]=pr[k]; }
            g_frames_left=jint(b,"frames",4);
            {   /* the turn key may stay down for only part of the step, which sets the realised yaw */
                unsigned tk=(unsigned)jint(b,"turn",0);
                if(g_turn&&g_turn!=tk){ dokey(g_turn,0); g_turn=0; }
                if(tk&&!g_turn) dokey(tk,1);
                g_turn=tk; g_turn_left=jint(b,"tf",g_frames_left);
            }
            {   const char *q=jfind(b,"look");
                g_look=q?(float)atof(q):0.f; g_look_n=g_look_left=(g_look!=0.f)?g_frames_left:0; g_look_done=0.f;
            }
            return;
        }
    }
}

/* ---- the frame hook ---- */
typedef void (*F_PPF)(ptr);
static F_PPF o_PPF;
static void srand_game(unsigned s){
    typedef void (__cdecl *F_S)(unsigned);
    F_S f=(F_S)(void*)GetProcAddress(GetModuleHandleA("msvcrt.dll"),"srand");
    if(f) f(s);
}
/* One frame of a look: the share of the step's turn for this frame, capped at the rotation speed
   the game itself allows now (1.75 rad/s, 0.1 while the flame burns), written as the body's new
   yaw before the frame runs. The rotation is a rate over the step's frames, never one snap. */
static void look_frame(ptr player,int dt_ms){
    ptr lm,am; V3 p; float yr=0,d,cap=0.f; ptr sec=NULL;
    g_look_left--;
    if(!player) return;
    d=g_look/(float)g_look_n;
    (void)am; cap=g_rot*(float)dt_ms/1000.f;
    if(d>cap) d=cap;
    if(d<-cap) d=-cap;
    if(d==0.f) return;
    lm=q1(A_Q_LINMOVE,player);
    if(!lm) return;
    VF(lm,V_LM_LASTFULL,void(*)(ptr,V3*,float*,ptr*))(lm,&p,&yr,&sec);
    VF(lm,V_LM_SETFULL,void(*)(ptr,const V3*,float,ptr))(lm,&p,yr+d,sec);
    decref(lm);
    g_look_done+=d;
}
static void hk_PPF(ptr self){
    static int ms_frac=0;
    g_pulse++;
    g_app=self; { static int c=0; if(c<3){ c++; logf_("ppf %d\n",c);} }
    if(g_phase==0){
        ptr level=FIELD(self,F_LEVEL);
        if(level){
            const char *nm=VF(level,V_ENT_NAME,const char*(*)(ptr))(level);
            { static int c=0; if(c<2){ c++; logf_("level ent %p name %s\n",level,nm?nm:"(null)"); } }
            if(nm&&!strcmp(nm,"menu")){
                ptr p=q1(A_Q_PROPS,level);
                if(p){
                    VF(p,V_PROP_SETLONG,void(*)(ptr,const char*,long))(p,"status",2L);
                    decref(p);
                    srand_game((unsigned)g_seed);
                    g_phase=1;
                    logf_("level requested\n");
                }
            }
        }
    } else if(g_phase==1){
        ptr level=FIELD(self,F_LEVEL);
        if(level&&FIELD(self,F_PLAYER)){
            const char *nm=VF(level,V_ENT_NAME,const char*(*)(ptr))(level);
            if(nm&&!strcmp(nm,"level")){
                ptr reg=((ptr(*)(void))(uintptr_t)A_OBJREG)();
                g_cd=q1(A_Q_COLLIDE,reg);
                g_phase=2;
                hook_setrot(FIELD(self,F_PLAYER));
                srand_game((unsigned)g_seed);
                logf_("level up, frame clock starts, cd=%p\n",g_cd);
            }
        }
    }
    if(g_phase==2){
        ptr player=FIELD(self,F_PLAYER);
        if(prop_long(player,"lives",0)<0) g_over=1;
        if(g_frames_left>0&&!g_over){
            int i; g_frames_left--; g_frame++;
            for(i=0;i<g_npu;i++) dokey(g_pu[i],0);
            g_npu=0;
            if(g_turn&&g_frames_left>0&&--g_turn_left<=0){ dokey(g_turn,0); g_turn=0; }
        }
        if(g_frames_left==0||g_over){ g_in_wait=1; wait_command(); g_in_wait=0; }
        if(g_look_left>0&&g_frames_left>0&&!g_over) look_frame(player,(ms_frac+100)/3);
    }
    /* 33, 33 and 34 ms in turn, so twelve frames are exactly 400 ms */
    ms_frac+=100; g_vt_ms+=ms_frac/3; ms_frac%=3;
    o_PPF(self);
}
static void (*o_Weapon)(ptr);
static void hk_Weapon(ptr self){ g_shots++; o_Weapon(self); }

static void fix_create_music(void){
    BYTE *t=(BYTE*)(uintptr_t)A_CREATEMUSIC; DWORD old;
    VirtualProtect(t,3,PAGE_EXECUTE_READWRITE,&old);
    t[0]=0xB0; t[1]=0x01; t[2]=0xC3;       /* mov al,1 ; ret : no music stream */
    VirtualProtect(t,3,old,&old);
}

/* first chance log, so a crash names its address */
static int readable(void *p){
    MEMORY_BASIC_INFORMATION m;
    return VirtualQuery(p,&m,sizeof m)&&m.State==MEM_COMMIT&&(m.Protect&(PAGE_READWRITE|PAGE_READONLY|PAGE_EXECUTE_READ|PAGE_EXECUTE_READWRITE))&&!(m.Protect&PAGE_GUARD);
}
static void log_addr(const char *tag,DWORD a){
    HMODULE m=NULL; char nm[MAX_PATH]="";
    GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,(LPCSTR)a,&m);
    if(m) GetModuleFileNameA(m,nm,sizeof nm);
    logf_("%s %08lx +%lx %s\n",tag,a,a-(DWORD)m,nm);
}
static LONG WINAPI on_crash(EXCEPTION_POINTERS *e){
    static volatile LONG busy=0; static int count=0;
    DWORD c=e->ExceptionRecord->ExceptionCode;
    if(c>=0xC0000000u&&count<6&&!InterlockedExchange(&busy,1)){
        CONTEXT *x=e->ContextRecord; DWORD *bp=(DWORD*)x->Ebp; int i;
        count++;
        logf_("EXC %08lx addr=%08lx\n",c,e->ExceptionRecord->ExceptionInformation[1]);
        log_addr(" eip",x->Eip);
        for(i=0;i<14&&readable(bp);i++){ log_addr(" ret",bp[1]); bp=(DWORD*)bp[0]; }
        { DWORD *sp=(DWORD*)x->Esp; for(i=0;i<40&&readable(sp+i);i++){ MEMORY_BASIC_INFORMATION m; if(VirtualQuery((void*)sp[i],&m,sizeof m)&&(m.Protect&(PAGE_EXECUTE_READ|PAGE_EXECUTE_READWRITE|PAGE_EXECUTE))) log_addr(" sp",sp[i]); } }
        busy=0;
    }
    return EXCEPTION_CONTINUE_SEARCH;
}

/* a stall names where the game thread sits */
static DWORD WINAPI watchdog(LPVOID u){
    uint64_t last=0; int same=0; (void)u;
    for(;;){
        DWORD t0=GetTickCount(); while(GetTickCount()-t0<5000) WaitForSingleObject(g_main,250);
        if(g_pulse!=last||g_in_wait){ last=g_pulse; same=0; continue; }
        if(++same==2){
            CONTEXT c; int i; DWORD *bp; memset(&c,0,sizeof c); c.ContextFlags=CONTEXT_FULL;
            SuspendThread(g_main); GetThreadContext(g_main,&c);
            logf_("STALL frame %llu\n",(unsigned long long)g_frame);
            log_addr(" eip",c.Eip); bp=(DWORD*)c.Ebp;
            for(i=0;i<16&&readable(bp);i++){ log_addr(" ret",bp[1]); bp=(DWORD*)bp[0]; }
            ResumeThread(g_main);
        }
    }
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE h,DWORD r,LPVOID p){
    (void)h;(void)p;
    if(r==DLL_PROCESS_ATTACH){
        const char *s=getenv("UFA_HOOK_PORT");
        static const BYTE pre[5]={0x55,0x89,0xe5,0x57,0x56};
        if(!s) return TRUE;
        s=getenv("UFA_HOOK_LOG"); if(s) strncpy(g_log,s,sizeof g_log-1);
        s=getenv("UFA_HOOK_SEED"); g_seed=s?atoi(s):1; g_seed_u=(unsigned)g_seed;
        s=getenv("UFA_HOOK_EYE"); g_eye_q=s?atoi(s):1000;
        s=getenv("UFA_HOOK_TRACE"); if(s) g_tr=fopen(s,"w");
        s=getenv("UFA_HOOK_W"); if(s) g_w=atoi(s);
        s=getenv("UFA_HOOK_H"); if(s) g_h=atoi(s);
        g_qpc_base=((uint64_t)(unsigned)g_seed+1)*0x100000000ULL;
        AddVectoredExceptionHandler(1,on_crash);
        SetErrorMode(SEM_FAILCRITICALERRORS|SEM_NOGPFAULTERRORBOX|SEM_NOOPENFILEERRORBOX);
        s=getenv("UFA_HOOK_DETHEAP"); if(s&&atoi(s)) detheap_install();   /* opt in: tried in the 1.1 pass, it did not remove the residual divergence */
        patch_module(GetModuleHandleA(NULL),0);
        if(memcmp((void*)(uintptr_t)A_PREPROCESS,pre,5)||memcmp((void*)(uintptr_t)A_WEAPON,pre,5)){
            logf_("unexpected exe bytes\n"); ExitProcess(6);
        }
        o_PPF=(F_PPF)inline_hook(A_PREPROCESS,(void*)hk_PPF,5);
        o_Weapon=(void(*)(ptr))inline_hook(A_WEAPON,(void*)hk_Weapon,5);
        fix_create_music();
        logf_("hook attached seed=%d\n",g_seed);
        DuplicateHandle(GetCurrentProcess(),GetCurrentThread(),GetCurrentProcess(),&g_main,0,FALSE,DUPLICATE_SAME_ACCESS);
        if(g_log[0]) CreateThread(NULL,0,watchdog,NULL,0,NULL);
        net_listen();
    }
    return TRUE;
}
