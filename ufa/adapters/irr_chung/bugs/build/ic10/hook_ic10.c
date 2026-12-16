/* UFA T1 hook for irr_chung: a proxy my_irr_wrapper.dll.
 *
 * Every wrapper export is forwarded to the renamed original
 * (my_irr_wrapper_orig.dll) except the handful overridden here. The exe and
 * Irrlicht.dll are byte identical on disk; extra behaviour comes from patching
 * their import tables in this process only.
 *
 * It gives lockstep (a virtual clock, 50 ms per game frame), input injection,
 * state read-out over newline delimited JSON on 127.0.0.1:UFA_HOOK_PORT, a
 * hidden window, silent audio and no modal dialogs. Nothing changes unless this
 * DLL is installed in a working copy (see hook/apply.py).
 */
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <windows.h>
#include <mmsystem.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <math.h>
#include <stdint.h>
#include <time.h>
/* IC10-BEGIN */
#include "ic10_eval.h"  /* IC10 evaluator: a no op unless UFA_BUGS names an IC10 id (bugs-work/ic10) */
static int g_ic_on=0,g_ic_started=0,g_ic_stepped=0,g_nbc=0; static int g_bc[IC_N];
/* IC10-END */

typedef void *ptr;

/* ---- originals ---- */
static HMODULE g_orig;
typedef void (__cdecl *F_Start)(int,int,int,unsigned,int,int,int,int);
typedef int  (__cdecl *F_Int)(void);
typedef void (__cdecl *F_Void)(void);
typedef void (__cdecl *F_Pos)(ptr,float,float,float);
typedef void (__cdecl *F_Font)(ptr,const wchar_t*,int,int,int,int);
typedef int  (__cdecl *F_Col)(float*,float*,ptr,float*);
typedef ptr  (__cdecl *F_Ptr)(void);
typedef unsigned (__cdecl *F_UInt)(void);
static F_Start o_Start; static F_Int o_Running; static F_Void o_EndScene;
static F_Pos o_SetPos, o_SetTarget; static F_Font o_Font; static F_Col o_Col;
static F_Ptr o_Comb;
static F_UInt o_Time; /* the engine timer, the clock the game itself reads */
typedef ptr (__cdecl *F_Cam)(float,float,float,float,float,float);
static F_Cam o_Cam;
#define GET(v,T,n) do{ if(!v) v=(T)(void*)GetProcAddress(g_orig,n); }while(0)

/* ---- virtual time ---- */
static volatile uint64_t g_vt_ms = 0;
static uint64_t g_qpc_base = 0, g_qpf = 10000000;
static BOOL WINAPI hk_QPC(LARGE_INTEGER *c){ c->QuadPart=(LONGLONG)(g_qpc_base+g_vt_ms*g_qpf/1000); return TRUE; }
static BOOL WINAPI hk_QPF(LARGE_INTEGER *f){ f->QuadPart=(LONGLONG)g_qpf; return TRUE; }
static DWORD WINAPI hk_Tick(void){ return (DWORD)g_vt_ms; }
static void WINAPI hk_Sleep(DWORD ms){ g_vt_ms += (ms>10000?10000:ms); }
static BOOL WINAPI hk_Prio(HANDLE h,DWORD c){ (void)h;(void)c; return TRUE; }
/* A fixed clock: the sun position and the chest date come from the wall clock. */
static long __cdecl hk_time(long *t){ long v=1288612800L; if(t)*t=v; return v; }

/* ---- window: stays hidden, never takes focus ---- */
static BOOL WINAPI hk_Show(HWND h,int c){ (void)h;(void)c; return FALSE; }
static HWND WINAPI hk_Active(HWND h){ return h; }
static BOOL WINAPI hk_Fg(HWND h){ (void)h; return TRUE; }

/* ---- dialogs and sound ---- */
#define NCTR 16
static const char *SND[NCTR]={"shoot","slash","click","impact2","impact","ouch","aah","boom","ping","ouch2",NULL};
static int g_snd[NCTR];
/* g_dialogs counts only the death notice, g_msgs every box the hook answered. */
static int g_dialogs=0,g_msgs=0;
static int WINAPI hk_Msg(HWND h,LPCSTR t,LPCSTR c,UINT u){ (void)h;(void)c;(void)u; g_msgs++; if(t&&strstr(t,"you are dead")) g_dialogs++; return IDOK; }
static MCIERROR WINAPI hk_Mci(LPCSTR cmd,LPSTR r,UINT n,HANDLE cb){
    (void)r;(void)n;(void)cb;
    if(!strncmp(cmd,"play ",5)){
        const char *s=cmd+5; int i;
        for(i=0;SND[i];i++){ size_t L=strlen(SND[i]); if(!strncmp(s,SND[i],L)&&s[L]==' '){ g_snd[i]++; break; } }
    }
    return 0;
}

/* ---- joystick: axes in integer units, range set by the fake device caps ---- */
/* The axis range is JMIN..JMAX, 15 units wide as in pass 1, so every axis value is
 * unchanged. JMIN is 100, not 0, so a large negative unit (a fast left turn or a
 * left look) stays a positive position: at JMIN 0 it wrapped as an unsigned DWORD
 * and set the view to a garbage angle (found 2026-11-04). */
#define JMIN 100
#define JMID (JMIN+8)
#define JMAX (JMIN+15)
static int g_jx=0,g_jy=0,g_jz=0,g_jr=0;
/* Contract 1.1 look: optional per frame yaw (x) and pitch (z) axis values for the
 * step, so a look is spread over the step's frames as a rate, never one snap. */
#define JFN 8
static int g_jxs[JFN],g_jzs[JFN],g_njf=0,g_fstep=0;
static MMRESULT WINAPI hk_JoyPos(UINT id,LPJOYINFOEX j){
    if(id!=0) return JOYERR_UNPLUGGED;
    j->dwXpos=(DWORD)(g_jx+JMID); j->dwYpos=(DWORD)(g_jy+JMID);
    j->dwZpos=(DWORD)(g_jz+JMID); j->dwRpos=(DWORD)(g_jr+JMID);
    j->dwUpos=j->dwVpos=JMID; j->dwButtons=0; j->dwPOV=0xFFFF;
    return JOYERR_NOERROR;
}
static MMRESULT WINAPI hk_JoyCaps(UINT_PTR id,LPJOYCAPSA c,UINT n){
    (void)n; if(id!=0) return JOYERR_UNPLUGGED;
    memset(c,0,sizeof(*c));
    c->wXmin=c->wYmin=c->wZmin=c->wRmin=JMIN; c->wUmin=c->wVmin=JMIN;
    c->wXmax=c->wYmax=c->wZmax=c->wRmax=JMAX; c->wUmax=c->wVmax=JMAX;
    c->wNumAxes=4; c->wMaxAxes=6; c->wNumButtons=16; c->wMaxButtons=32;
    c->wCaps=JOYCAPS_HASZ|JOYCAPS_HASR;
    return JOYERR_NOERROR;
}

/* ---- import table patching ---- */
static int patch_iat(HMODULE mod,const char *dll,const char *fn,void *rep){
    BYTE *b=(BYTE*)mod; IMAGE_DOS_HEADER *d=(void*)b; IMAGE_NT_HEADERS *nt=(void*)(b+d->e_lfanew);
    IMAGE_DATA_DIRECTORY dir=nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
    IMAGE_IMPORT_DESCRIPTOR *im=(void*)(b+dir.VirtualAddress); int n=0;
    for(;im->Name;im++){
        if(_stricmp((char*)(b+im->Name),dll)) continue;
        IMAGE_THUNK_DATA *o=(void*)(b+(im->OriginalFirstThunk?im->OriginalFirstThunk:im->FirstThunk));
        IMAGE_THUNK_DATA *f=(void*)(b+im->FirstThunk);
        for(;o->u1.AddressOfData;o++,f++){
            if(o->u1.Ordinal&IMAGE_ORDINAL_FLAG) continue;
            IMAGE_IMPORT_BY_NAME *nm=(void*)(b+o->u1.AddressOfData);
            if(strcmp((char*)nm->Name,fn)) continue;
            DWORD old; VirtualProtect(&f->u1.Function,4,PAGE_READWRITE,&old);
            f->u1.Function=(DWORD)(uintptr_t)rep; VirtualProtect(&f->u1.Function,4,old,&old); n++;
        }
    }
    return n;
}
static char g_log[256];
static void logf_(const char *fmt,...){
    va_list a; FILE *f=fopen(g_log[0]?g_log:"ufa_hook.log","a"); if(!f) return;
    va_start(a,fmt); vfprintf(f,fmt,a); va_end(a); fclose(f);
}
static void patch_all(void){
    HMODULE exe=GetModuleHandleA(NULL), irr=GetModuleHandleA("Irrlicht.dll");
    int n=0; LARGE_INTEGER f; QueryPerformanceFrequency(&f); g_qpf=(uint64_t)f.QuadPart;
    n+=patch_iat(exe,"KERNEL32.dll","QueryPerformanceCounter",hk_QPC);
    n+=patch_iat(exe,"KERNEL32.dll","GetTickCount",hk_Tick);
    n+=patch_iat(exe,"KERNEL32.dll","Sleep",hk_Sleep);
    n+=patch_iat(exe,"KERNEL32.dll","SetPriorityClass",hk_Prio);
    n+=patch_iat(exe,"msvcrt.dll","time",hk_time);
    n+=patch_iat(exe,"USER32.dll","MessageBoxA",hk_Msg);
    n+=patch_iat(exe,"WINMM.DLL","mciSendStringA",hk_Mci);
    n+=patch_iat(exe,"WINMM.DLL","joyGetPosEx",hk_JoyPos);
    n+=patch_iat(exe,"WINMM.DLL","joyGetDevCapsA",hk_JoyCaps);
    if(irr){
        n+=patch_iat(irr,"KERNEL32.dll","QueryPerformanceCounter",hk_QPC);
        n+=patch_iat(irr,"KERNEL32.dll","QueryPerformanceFrequency",hk_QPF);
        n+=patch_iat(irr,"KERNEL32.dll","GetTickCount",hk_Tick);
        n+=patch_iat(irr,"USER32.dll","ShowWindow",hk_Show);
        n+=patch_iat(irr,"USER32.dll","SetActiveWindow",hk_Active);
        n+=patch_iat(irr,"USER32.dll","SetForegroundWindow",hk_Fg);
    }
    logf_("patched %d iat slots irr=%p\n",n,(void*)irr);
}

/* Records a crash in hook.log. The handler changes nothing: it logs and lets the process die. */
static LONG WINAPI hk_crash(EXCEPTION_POINTERS *e){
    uintptr_t ip=(uintptr_t)e->ExceptionRecord->ExceptionAddress; HMODULE m=NULL; char nm[64]="?";
    GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,(LPCSTR)ip,&m);
    if(m) GetModuleFileNameA(m,nm,sizeof nm);
    logf_("CRASH code=%08lx ip=%p mod=%s base=%p info=%p,%p\n",e->ExceptionRecord->ExceptionCode,(void*)ip,nm,(void*)m,
          (void*)e->ExceptionRecord->ExceptionInformation[0],(void*)e->ExceptionRecord->ExceptionInformation[1]);
    return EXCEPTION_CONTINUE_SEARCH;
}

/* First chance record of a fatal class exception, in case a handler above swallows it. */
static LONG WINAPI hk_veh(EXCEPTION_POINTERS *e){
    static int n=0; DWORD c=e->ExceptionRecord->ExceptionCode;
    if((c&0xF0000000)==0xC0000000&&n++<5) logf_("FIRSTCHANCE code=%08lx ip=%p frame=%u\n",c,e->ExceptionRecord->ExceptionAddress,(unsigned)g_vt_ms);
    return EXCEPTION_CONTINUE_SEARCH;
}

BOOL WINAPI DllMain(HINSTANCE h,DWORD r,LPVOID p){
    (void)h;(void)p;
    if(r==DLL_PROCESS_ATTACH){
        const char *s=getenv("UFA_HOOK_LOG"); if(s) strncpy(g_log,s,255);
        s=getenv("UFA_HOOK_SEED");
        g_qpc_base=((uint64_t)(s?strtoul(s,0,10):1)+1)*4294967296ULL;
        g_orig=GetModuleHandleA("my_irr_wrapper_orig.dll");
        if(!g_orig) g_orig=LoadLibraryA("my_irr_wrapper_orig.dll");
        patch_all();
/* IC10-BEGIN */
        g_ic_on=ic_live_parse_armed(getenv("UFA_BUGS"))>0;
/* IC10-END */
        SetUnhandledExceptionFilter(hk_crash);
        AddVectoredExceptionHandler(0,hk_veh);
    }
    if(r==DLL_PROCESS_DETACH) logf_("DETACH vt=%u fast=%d\n",(unsigned)g_vt_ms,p!=NULL);
    return TRUE;
}

/* ---- input queues ---- */
typedef struct { unsigned key,dir,flags; } KEv;
#define QN 64
static KEv g_kq[QN]; static int g_kh=0,g_kt=0; static KEv g_kcur;
static void kpush(unsigned k,unsigned d){ g_kq[g_kt%QN].key=k; g_kq[g_kt%QN].dir=d; g_kq[g_kt%QN].flags=0; g_kt++; }
__declspec(dllexport) int __cdecl IrrKeyEventAvailable(void){ return g_kh<g_kt; }
__declspec(dllexport) void* __cdecl IrrReadKeyEvent(void){ g_kcur=g_kq[g_kh%QN]; g_kh++; return &g_kcur; }
__declspec(dllexport) int __cdecl IrrMouseEventAvailable(void){ return 0; }
static struct{unsigned a;float d;int x,y;} g_mev;
__declspec(dllexport) void* __cdecl IrrReadMouseEvent(void){ return &g_mev; }
__declspec(dllexport) void __cdecl IrrSetMousePosition(float *x,float *y){ (void)x;(void)y; }
__declspec(dllexport) void __cdecl IrrDisplayMouse(unsigned s){ (void)s; }

/* ---- state capture ---- */
static ptr g_cam=NULL, g_comb=NULL;
static float g_px,g_py,g_pz,g_dx=1,g_dy,g_dz;
static int g_vie=-1,g_mun=-1,g_mun_seen=0;
static int g_target_since=0,g_target_total=0;

__declspec(dllexport) ptr __cdecl IrrCreateCombinedCollisionGroup(void){
    GET(o_Comb,F_Ptr,"IrrCreateCombinedCollisionGroup"); g_comb=o_Comb(); return g_comb; }
/* The game adds camera2 (third person) first and the first person camera second. */
__declspec(dllexport) ptr __cdecl IrrAddCamera(float a,float b,float c,float d,float e,float f){
    static int n=0; ptr r;
    GET(o_Cam,F_Cam,"IrrAddCamera"); r=o_Cam(a,b,c,d,e,f);
    if(++n==2) g_cam=r;
    return r;
}
__declspec(dllexport) void __cdecl IrrSetNodePosition(ptr n,float x,float y,float z){
    GET(o_SetPos,F_Pos,"IrrSetNodePosition");
    if(n==g_cam){ g_px=x;g_py=y;g_pz=z; }
    o_SetPos(n,x,y,z);
}
__declspec(dllexport) void __cdecl IrrSetCameraTarget(ptr c,float x,float y,float z){
    GET(o_SetTarget,F_Pos,"IrrSetCameraTarget");
    if(c==g_cam){
        float dx=x-g_px,dy=y-g_py,dz=z-g_pz,l=sqrtf(dx*dx+dy*dy+dz*dz);
        if(l>1){g_dx=dx/l;g_dy=dy/l;g_dz=dz/l;}
        g_target_since++; g_target_total++;
    }
    o_SetTarget(c,x,y,z);
}
/* selectweap loads objects/<weap>.obj, so this is the game's own weapon name. */
static char g_weap[32]="";
typedef ptr (__cdecl *F_Mesh)(const char*); static F_Mesh o_Mesh;
__declspec(dllexport) ptr __cdecl IrrGetMesh(const char *path){
    GET(o_Mesh,F_Mesh,"IrrGetMesh");
    if(path&&!strncmp(path,"objects/",8)){ const char *e=strstr(path,".obj"); int L=e?(int)(e-path)-8:0;
        if(L>0&&L<32&&!strchr(path+8,'/')){ memcpy(g_weap,path+8,L); g_weap[L]=0; } }
    return o_Mesh(path);
}
__declspec(dllexport) void __cdecl Irr2DFontDraw(ptr f,const wchar_t *t,int a,int b,int c,int d){
    GET(o_Font,F_Font,"Irr2DFontDraw");
    if(t){
        if(!wcsncmp(t,L"vie ",4)) g_vie=_wtoi(t+4);
        else if(!wcsncmp(t,L"Munition ",9)){ g_mun=_wtoi(t+9); g_mun_seen=1; }
    }
    o_Font(f,t,a,b,c,d);
}

/* ---- memory: the game's monster arrays ----
 * They are dynamic arrays on the FreeBASIC heap and their descriptors live on
 * main's stack, so they are found by content. The save file has just been parsed
 * when IrrStart runs, so the arrays still hold the exact shipped values. mxx is
 * allocated alone; myy, mzz, mdir, mhit, monsterrot and monstervie are 0x60 apart. */
#define NM 20
static float *g_arr[8]; static int g_narr=0;
static float *scan_floats(const float *v,int n){
    BYTE *a=(BYTE*)0x10000; MEMORY_BASIC_INFORMATION m;
    while((uintptr_t)a<0x70000000&&VirtualQuery(a,&m,sizeof m)){
        if(m.State==MEM_COMMIT&&m.Type==MEM_PRIVATE&&(m.Protect&(PAGE_READWRITE|PAGE_WRITECOPY))&&!(m.Protect&PAGE_GUARD)){
            float *p=(float*)m.BaseAddress; size_t c=m.RegionSize/4,k;
            for(k=0;k+n<c;k++) if(p[k]==v[0]&&!memcmp(p+k,v,n*4)) return p+k;
        }
        a=(BYTE*)m.BaseAddress+m.RegionSize;
    }
    return NULL;
}
/* Every match of v, for the candidate nearest a reference address. */
static float *scan_nearest(const float *v,int n,const BYTE *ref,int *count){
    BYTE *a=(BYTE*)0x10000; MEMORY_BASIC_INFORMATION m; float *best=NULL; uintptr_t bd=~(uintptr_t)0;
    *count=0;
    while((uintptr_t)a<0x70000000&&VirtualQuery(a,&m,sizeof m)){
        if(m.State==MEM_COMMIT&&m.Type==MEM_PRIVATE&&(m.Protect&(PAGE_READWRITE|PAGE_WRITECOPY))&&!(m.Protect&PAGE_GUARD)){
            float *p=(float*)m.BaseAddress; size_t c=m.RegionSize/4,k;
            for(k=0;k+n<c;k++) if(p[k]==v[0]&&!memcmp(p+k,v,n*4)){
                uintptr_t d=(uintptr_t)(p+k)>(uintptr_t)ref?(uintptr_t)(p+k)-(uintptr_t)ref:(uintptr_t)ref-(uintptr_t)(p+k);
                (*count)++; if(d<bd){ bd=d; best=p+k; } }
        }
        a=(BYTE*)m.BaseAddress+m.RegionSize;
    }
    return best;
}
/* IC10-BEGIN */
/* IC10 b2: the monster height array by the save's own values (monsters 1..3 of the canonical ini), the match nearest ref */
static float *ic_find_myy(const BYTE *ref,int *count){
    static const float vy[3]={1701.981f,161.3339f,1804.679f};
    BYTE *a=(BYTE*)0x10000; MEMORY_BASIC_INFORMATION m; float *best=NULL; uintptr_t bd=~(uintptr_t)0;
    *count=0;
    while((uintptr_t)a<0x70000000&&VirtualQuery(a,&m,sizeof m)){
        if(m.State==MEM_COMMIT&&m.Type==MEM_PRIVATE&&(m.Protect&(PAGE_READWRITE|PAGE_WRITECOPY))&&!(m.Protect&PAGE_GUARD)){
            float *p=(float*)m.BaseAddress; size_t c=m.RegionSize/4,k; int j;
            for(k=0;k+3<c;k++){
                for(j=0;j<3;j++){ float d=p[k+j]-vy[j]; if(!(d<0.01f&&d>-0.01f)) break; }
                if(j==3){ uintptr_t q=(uintptr_t)(p+k),d=q>(uintptr_t)ref?q-(uintptr_t)ref:(uintptr_t)ref-q;
                    (*count)++; if(d<bd){ bd=d; best=p+k; } }
            }
        }
        a=(BYTE*)m.BaseAddress+m.RegionSize;
    }
    return best;
}
/* IC10-END */
static void find_arrays(void){
    static const float vx[3]={29658.03f,28202.03f,30690.03f}, vz[3]={78176.48f,70204.48f,79843.48f};
    float *x=scan_floats(vx,3),*z=scan_floats(vz,3);
    g_narr=0;
    if(!x||!z){ logf_("monster arrays not found x=%p z=%p\n",(void*)x,(void*)z); return; }
    g_arr[0]=x-1; g_arr[2]=z-1;
    g_arr[1]=(float*)((BYTE*)g_arr[2]-0x60);
/* IC10-BEGIN */
    { int cy=0; float *y=ic_find_myy((BYTE*)g_arr[2],&cy);
      logf_("IC10 myy candidates=%d found=%p (mzz%+ld) fixed_offset=%p same=%d\n",cy,(void*)(y?y-1:NULL),
            y?(long)((BYTE*)(y-1)-(BYTE*)g_arr[2]):0L,(void*)g_arr[1],y?(y-1==g_arr[1]):-1);
      if(y) g_arr[1]=y-1; }
/* IC10-END */
    /* monstervie: found by the save's own values (canonical ini, monsters 1..20), the
     * match nearest mzz. Pass 1 assumed mzz+0x180, which holds only for one heap layout:
     * the 2026-11-04 rebuild moved the arrays and that offset read zeros. */
    {
        static const float vv[NM]={100,100,100,100,100,400,400,100,100,100,100,100,100,150,150,300,550,800,700,800};
        int cnt=0; float *v=scan_nearest(vv,NM,(BYTE*)g_arr[2],&cnt);
        if(!v){ logf_("monstervie not found\n"); return; }
        g_arr[5]=v-1;
        logf_("monstervie candidates=%d chosen=%p (mzz%+ld)\n",cnt,(void*)g_arr[5],(long)((BYTE*)g_arr[5]-(BYTE*)g_arr[2]));
    }
    g_narr=6;
    logf_("mxx=%p mzz=%p myy1=%f vie1=%f vie6=%f vie20=%f\n",(void*)g_arr[0],(void*)g_arr[2],g_arr[1][1],g_arr[5][1],g_arr[5][6],g_arr[5][20]);
}

/* ---- socket ---- */
static SOCKET g_ls=INVALID_SOCKET,g_s=INVALID_SOCKET;
static void net_listen(void){
    WSADATA w; struct sockaddr_in a; const char *pt=getenv("UFA_HOOK_PORT"); int one=1;
    WSAStartup(MAKEWORD(2,2),&w);
    g_ls=socket(AF_INET,SOCK_STREAM,0);
    setsockopt(g_ls,SOL_SOCKET,SO_REUSEADDR,(char*)&one,sizeof one);
    memset(&a,0,sizeof a); a.sin_family=AF_INET; a.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    a.sin_port=htons((u_short)(pt?atoi(pt):40640));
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
        {int r=recv(g_s,g_rb+g_rn,(int)sizeof(g_rb)-g_rn,0);
        if(r<=0) return -1;
        g_rn+=r;}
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

/* ---- screenshot ---- */
static char g_shot[260]; static int g_w=800,g_h=600;
typedef void (WINAPI *F_RP)(int,int,int,int,unsigned,unsigned,void*);
__declspec(dllexport) void __cdecl IrrEndScene(void){
    GET(o_EndScene,F_Void,"IrrEndScene");
    if(g_shot[0]){
        F_RP rp=(F_RP)(void*)GetProcAddress(GetModuleHandleA("opengl32.dll"),"glReadPixels");
        BYTE *px=malloc(g_w*g_h*3); FILE *f=fopen(g_shot,"wb");
        if(rp&&px&&f){
            int y; rp(0,0,g_w,g_h,0x1907/*RGB*/,0x1401,px);
            fprintf(f,"P6 %d %d 255\n",g_w,g_h);
            for(y=g_h-1;y>=0;y--) fwrite(px+y*g_w*3,3,g_w,f);
        }
        if(f)fclose(f);
        free(px); g_shot[0]=0;
    }
    o_EndScene();
}

/* ---- the lockstep point ---- */
static int g_frames_left=0; static uint64_t g_frame=0; static int g_modal=0;
static unsigned g_held[8]; static int g_nheld=0;
static unsigned g_pu[8]; static int g_npu=0;   /* presses released one frame later */
#define OUTCAP 16384
static char g_out[OUTCAP];
static void send_all(const char *p,int n){ while(n>0){ int r=send(g_s,p,n,0); if(r<=0) ExitProcess(4); p+=r;n-=r; } }
/* Pass 3 (2026-11-04): the line of sight point is the per monster aim point, the same
 * table as AIM_HEIGHT in adapter.py, read from each kind's own hit volume (ADAPTER.md,
 * "Pass 3 audit fixes"). Index = monster number, whose kind is fixed by the game's own
 * Select Case im. 1-5 zumlin md2 (box -121..+131, crouch top +56), 6-7 ninja (box 0..+240),
 * 8-13 ant (box 0..+50), 14-20 spider and lion (gun sphere centred +90, radius >= 111). */
static const float AIMH[NM+1]={0.f, 20.f,20.f,20.f,20.f,20.f, 150.f,150.f,
    25.f,25.f,25.f,25.f,25.f,25.f, 90.f,90.f,90.f,90.f, 90.f,90.f,90.f};
static int clos(float *a,float *b){ /* 1 clear, 0 blocked, -1 unknown */
    float o[3]; GET(o_Col,F_Col,"IrrGetCollisionPoint");
    if(!g_comb) return -1;
    return o_Col(a,b,g_comb,o)?0:1;
}
static void reply_state(void){
    int n=0,i,m;
    GET(o_Time,F_UInt,"IrrGetTime");
    n+=snprintf(g_out+n,OUTCAP-n,"{\"frame\":%llu,\"t\":%llu,\"et\":%u,\"msgs\":%d,\"weap\":\"%s\",\"p\":[%.3f,%.3f,%.3f],\"d\":[%.5f,%.5f,%.5f],\"vie\":%d,\"mun\":%d,\"modal\":%d,\"dlg\":%d,\"narr\":%d,\"snd\":[",
        (unsigned long long)g_frame,(unsigned long long)g_vt_ms,o_Time(),g_msgs,g_weap,g_px,g_py,g_pz,g_dx,g_dy,g_dz,g_vie,g_mun_seen?g_mun:-1,g_modal,g_dialogs,g_narr);
    for(i=0;SND[i];i++) n+=snprintf(g_out+n,OUTCAP-n,"%s%d",i?",":"",g_snd[i]);
    n+=snprintf(g_out+n,OUTCAP-n,"],\"m\":[");
    if(g_narr>=6){
        float eye[3]; eye[0]=g_px;eye[1]=g_py;eye[2]=g_pz;
        for(m=1;m<=NM;m++){
            float mp[3]; float dx,dz; int los;
            mp[0]=g_arr[0][m]; mp[1]=g_arr[1][m]+AIMH[m]; mp[2]=g_arr[2][m];
            dx=mp[0]-eye[0]; dz=mp[2]-eye[2];
            los=(dx*dx+dz*dz<9e8f)?clos(eye,mp):0;
            n+=snprintf(g_out+n,OUTCAP-n,"%s[%.2f,%.2f,%.2f,%.2f,%d]",m>1?",":"",g_arr[0][m],g_arr[1][m],g_arr[2][m],g_arr[5][m],los);
        }
    }
    n+=snprintf(g_out+n,OUTCAP-n,"]}\n");
/* IC10-BEGIN */
    if(g_ic_on){ /* the private channel: cause numbers of armed causes whose gate passed at this step, and the armed list */
        int k,a[IC_N],na=ic_live_armed_list(a,IC_N); n-=2;
        if(g_nbc>0){ n+=snprintf(g_out+n,OUTCAP-n,",\"bc\":["); for(k=0;k<g_nbc;k++) n+=snprintf(g_out+n,OUTCAP-n,"%s%d",k?",":"",g_bc[k]); n+=snprintf(g_out+n,OUTCAP-n,"]"); }
        n+=snprintf(g_out+n,OUTCAP-n,",\"ba\":["); for(k=0;k<na;k++) n+=snprintf(g_out+n,OUTCAP-n,"%s%d",k?",":"",a[k]);
        n+=snprintf(g_out+n,OUTCAP-n,"]}\n");
    }
/* IC10-END */
    send_all(g_out,n);
}
static void wait_command(void){
    char b[1024],s[260];
    if(g_s==INVALID_SOCKET){
        int one=1;
        g_s=accept(g_ls,NULL,NULL);
        if(g_s==INVALID_SOCKET) ExitProcess(5);
        setsockopt(g_s,IPPROTO_TCP,1/*NODELAY*/,(char*)&one,sizeof one);
    }
    for(;;){
        if(recv_line(b,sizeof b)<0) ExitProcess(0);
        jstr(b,"cmd",s,sizeof s);
        if(!strcmp(s,"state")){ reply_state(); continue; }
        if(!strcmp(s,"close")) ExitProcess(0);
        if(!strcmp(s,"peek")){ /* hex dump, for development */
            unsigned a=(unsigned)strtoul(jfind(b,"addr"),0,10); int c=jint(b,"n",64),i,n=0;
            if(c>4000)c=4000;
            n+=snprintf(g_out,OUTCAP,"{\"hex\":\"");
            for(i=0;i<c;i++) n+=snprintf(g_out+n,OUTCAP-n,"%02x",((BYTE*)(uintptr_t)a)[i]);
            n+=snprintf(g_out+n,OUTCAP-n,"\"}\n"); send_all(g_out,n); continue;
        }
        if(!strcmp(s,"shot")){ jstr(b,"path",g_shot,sizeof g_shot); g_frames_left=1; g_njf=0; return; }
        if(!strcmp(s,"step")){
            int nk=0,k; unsigned want[8]; const char *p=jfind(b,"held");
            if(p&&*p=='['){ p++; while(*p&&*p!=']'&&nk<8){ want[nk++]=(unsigned)atoi(p); while(*p&&*p!=','&&*p!=']')p++; if(*p==',')p++; } }
            for(k=0;k<g_nheld;k++){ int j,keep=0; for(j=0;j<nk;j++) if(want[j]==g_held[k]) keep=1; if(!keep) kpush(g_held[k],0); }
            for(k=0;k<nk;k++){ int j,had=0; for(j=0;j<g_nheld;j++) if(want[k]==g_held[j]) had=1; if(!had) kpush(want[k],1); }
            g_nheld=nk; memcpy(g_held,want,sizeof want);
            p=jfind(b,"press");
            if(p&&*p=='['){ p++; while(*p&&*p!=']'){ unsigned v=(unsigned)atoi(p); kpush(v,1); if(g_npu<8) g_pu[g_npu++]=v; while(*p&&*p!=','&&*p!=']')p++; if(*p==',')p++; } }
            g_jx=jint(b,"jx",0); g_jy=jint(b,"jy",0); g_jz=jint(b,"jz",0); g_jr=jint(b,"jr",0);
            g_frames_left=jint(b,"frames",3);
            g_njf=0; p=jfind(b,"jxs");
            if(p&&*p=='['){ const char *q=jfind(b,"jzs"); p++; if(q&&*q=='[') q++;
                while(*p&&*p!=']'&&g_njf<JFN){ g_jxs[g_njf]=atoi(p); g_jzs[g_njf]=q?atoi(q):0; g_njf++;
                    while(*p&&*p!=','&&*p!=']')p++; if(*p==',')p++;
                    if(q){ while(*q&&*q!=','&&*q!=']')q++; if(*q==',')q++; } } }
            g_fstep=g_frames_left;
/* IC10-BEGIN */
            g_ic_stepped=1;
/* IC10-END */
            return;
        }
    }
}
/* IC10-BEGIN */
/* the end of a control step (and the reset point): the values reply_state prints, taken where it takes them */
static void ic_step_end(void){
    IcRaw r; int is_reset=!g_ic_started;
    if(!is_reset&&!g_ic_stepped) return;
    GET(o_Time,F_UInt,"IrrGetTime");
    r.px=g_px;r.py=g_py;r.pz=g_pz;r.dx=g_dx;r.dy=g_dy;r.dz=g_dz;r.et=o_Time();
    r.vie=g_vie;r.mun=g_mun_seen?g_mun:-1;r.dlg=g_dialogs;memcpy(r.snd,g_snd,sizeof r.snd);r.weap=g_weap;r.narr=g_narr;
    r.mx=g_narr>=6?g_arr[0]:NULL;r.my=g_narr>=6?g_arr[1]:NULL;r.mz=g_narr>=6?g_arr[2]:NULL;r.mv=g_narr>=6?g_arr[5]:NULL;
    g_nbc=ic_live_step(&r,is_reset,g_bc,IC_N);
    g_ic_started=1; g_ic_stepped=0;
}
/* IC10-END */
__declspec(dllexport) int __cdecl IrrRunning(void){
    GET(o_Running,F_Int,"IrrRunning");
    if(g_vie>=0 && g_target_total>0){
        if(g_frames_left>0){
            if(g_target_since==0){ g_modal++; kpush(13,1); kpush(13,0); }
            else {
                int i; for(i=0;i<g_npu;i++) kpush(g_pu[i],0);
                g_npu=0; g_frames_left--; g_frame++;
            }
        }
/* IC10-BEGIN */
        if(g_frames_left==0&&g_ic_on) ic_step_end();
/* IC10-END */
        if(g_frames_left==0) wait_command();
        if(g_njf>0&&g_frames_left>0){ int ix=g_fstep-g_frames_left; if(ix<0)ix=0; if(ix>=g_njf)ix=g_njf-1;
            g_jx=g_jxs[ix]; g_jz=g_jzs[ix]; }
    }
    g_target_since=0;
    g_vt_ms+=50;
    {int rr=o_Running(); if(!rr) logf_("IrrRunning returned 0 vt=%u\n",(unsigned)g_vt_ms); return rr;}
}
__declspec(dllexport) void __cdecl IrrStart(int dt,int w,int h,unsigned bpp,int fs,int shadows,int cap,int vs){
    GET(o_Start,F_Start,"IrrStart");
    (void)fs;
    net_listen();
    find_arrays();
    logf_("IrrStart asked %dx%d, using %dx%d windowed\n",w,h,g_w,g_h);
    o_Start(dt,g_w,g_h,bpp,0,shadows,cap,vs);
}
