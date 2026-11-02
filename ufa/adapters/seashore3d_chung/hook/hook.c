/* UFA T1 hook for seashore3D_chung: a proxy loadobj_chung.dll.
 *
 * The exe imports one function from loadobj_chung.dll, so a proxy of that DLL is
 * loaded before the game starts. Every export forwards to the renamed original
 * (loadobj_chung_orig.dll). The exe is byte identical on disk; extra behaviour
 * comes from patching its import table in this process only.
 *
 * It gives lockstep on SwapBuffers (a virtual clock, 30 game frames per game
 * second, 4 frames per control step), input through GetKeyState, state read-out
 * from the exe's globals at their fixed addresses (no ASLR, image base 0x400000)
 * over newline delimited JSON on 127.0.0.1:UFA_HOOK_PORT, a hidden window, silent
 * audio and an in-process reset that restores .data and .bss from a snapshot.
 * Rendering stays on: the game's collision reads the depth buffer (getdepth).
 */
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <windows.h>
#include <mmsystem.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <stdint.h>

/* ---- addresses in seashore3D_chung.exe, sha256 pinned by hook/apply.py ---- */
#define F(a) (*(volatile float*)(a))
#define D(a) (*(volatile double*)(a))
#define I(a) (*(volatile int*)(a))
#define A_DX        0x4491c0
#define A_DZ        0x4491d8
#define A_SANDZ     0x4491dc
#define A_SANDX     0x453228
#define A_SANDY     0x45322c
#define A_O1        0x453710
#define A_MZH       0x4531f0
#define A_LADYX     0x453230
#define A_LADYY     0x453234
#define A_LADYZ     0x453238
#define A_GIRLX     0x474e730
#define A_GIRLZ     0x474e738
#define A_VIE       0x449d3c
#define A_LDIST     0x449d38
#define A_LDO1      0x474e758
#define A_TATTACK   0x475e758
#define A_TIMEHIT   0x453210
#define A_IWEAPON   0x474e9e4
#define A_ILADY     0x474e9d4
#define A_TTYREX    0x45321c
#define A_IGIRL     0x449178
#define A_TRUN      0x4531c4
#define DATA_LO     0x448000
#define DATA_N      0x27ec
#define BSS_LO      0x452000
#define BSS_N       0x43275c0
typedef float (__stdcall *F_Height)(float,float);
typedef void  (__stdcall *F_Rand)(double,int);
#define GETHEIGHT ((F_Height)0x4160e0)
#define FB_RANDOMIZE ((F_Rand)0x43b0a0)
typedef double (__stdcall *F_Timer)(void);
#define FB_TIMER ((F_Timer)0x43dd90)

/* ---- render size: the desktop size the game believes it has ---- */
#define RW 960
#define RH 540

/* ---- log ---- */
static char g_log[256];
static void logf_(const char *fmt,...){
    va_list a; FILE *f=fopen(g_log[0]?g_log:"ufa_hook.log","a"); if(!f) return;
    va_start(a,fmt); vfprintf(f,fmt,a); va_end(a); fclose(f);
}

/* ---- virtual time: 30 frames per game second ---- */
static uint64_t g_frame=0;
#define QPF 10000000ULL
#define BASE_S 1000ULL
static uint64_t vticks(void){ return BASE_S*QPF+g_frame*QPF/30ULL; }
static BOOL WINAPI hk_QPC(LARGE_INTEGER *c){ c->QuadPart=(LONGLONG)vticks(); return TRUE; }
static BOOL WINAPI hk_QPF(LARGE_INTEGER *f){ f->QuadPart=(LONGLONG)QPF; return TRUE; }
static DWORD WINAPI hk_Tick(void){ return (DWORD)(vticks()/(QPF/1000ULL)); }
/* Sleep is frame pacing or an input debounce. Game time advances per frame only,
 * so every control step is exactly 133.33 ms however the game asks to wait. */
static void WINAPI hk_Sleep(DWORD ms){ (void)ms; }
static long __cdecl hk_time(long *t){ long v=1288612800L; if(t)*t=v; return v; }

/* ---- window: hidden, never takes focus, believes the desktop is RW+14 by RH+70 ---- */
typedef HWND (WINAPI *F_CW)(DWORD,LPCSTR,LPCSTR,DWORD,int,int,int,int,HWND,HMENU,HINSTANCE,LPVOID);
static F_CW o_CW;
static HWND WINAPI hk_CW(DWORD ex,LPCSTR c,LPCSTR t,DWORD st,int x,int y,int w,int h,HWND p,HMENU m,HINSTANCE i,LPVOID v){
    if(!p) st&=~WS_VISIBLE;
    return o_CW(ex,c,t,st,x,y,w,h,p,m,i,v);
}
static BOOL WINAPI hk_Show(HWND h,int c){ (void)h;(void)c; return FALSE; }
static BOOL WINAPI hk_Fg(HWND h){ (void)h; return TRUE; }
static HWND WINAPI hk_SetFocus(HWND h){ (void)h; return NULL; }
static HWND WINAPI hk_GetFocus(void){ return NULL; }
static HWND WINAPI hk_SetCapture(HWND h){ (void)h; return NULL; }
static BOOL WINAPI hk_SetCursorPos(int x,int y){ (void)x;(void)y; return TRUE; }
static int WINAPI hk_Metrics(int i){
    if(i==SM_CXSCREEN) return RW+14;
    if(i==SM_CYSCREEN) return RH+70;
    return GetSystemMetrics(i);
}
static int WINAPI hk_Caps(HDC d,int i){
    if(i==HORZRES) return RW+14;
    if(i==VERTRES) return RH+70;
    return GetDeviceCaps(d,i);
}

typedef BOOL (WINAPI *F_Enum)(LPCSTR,DWORD,DEVMODEA*);
static F_Enum o_Enum;
/* FreeBASIC's ScreenInfo reads the desktop size from here. */
static BOOL WINAPI hk_Enum(LPCSTR d,DWORD m,DEVMODEA *dm){
    BOOL r=o_Enum(d,m,dm);
    if(r&&dm){ dm->dmPelsWidth=RW+14; dm->dmPelsHeight=RH+70; }
    return r;
}

/* ---- dialogs and sound ---- */
#define NSND 8
static const char *SND[NSND+1]={"slash","impact","dinosaur","foot","thunder","subwater","seagull","rain",NULL};
static int g_snd[NSND];
static int g_dialogs=0;
static int WINAPI hk_Msg(HWND h,LPCSTR t,LPCSTR c,UINT u){ (void)h;(void)u; g_dialogs++; logf_("dialog %s: %s\n",c?c:"",t?t:""); return IDOK; }
static MCIERROR WINAPI hk_Mci(LPCSTR cmd,LPSTR r,UINT n,HANDLE cb){
    (void)r;(void)n;(void)cb;
    if(!strncmp(cmd,"play ",5)){
        const char *s=cmd+5; int i;
        for(i=0;SND[i];i++){ size_t L=strlen(SND[i]); if(!strncmp(s,SND[i],L)&&s[L]==' '){ g_snd[i]++; break; } }
    }
    return 0;
}

/* ---- keys: the game reads them only through GetKeyState ---- */
static unsigned char g_key[256];
static int g_shift_seen=0;
static SHORT WINAPI hk_Key(int k){
    if(k==VK_SHIFT) g_shift_seen=1;     /* tested only in the main loop */
    return g_key[k&255]?(SHORT)0x8000:0;
}

/* ---- import table patching ---- */
static int patch_iat(HMODULE mod,const char *dll,const char *fn,void *rep,void **old_out){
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
            if(old_out) *old_out=(void*)(uintptr_t)f->u1.Function;
            f->u1.Function=(DWORD)(uintptr_t)rep; VirtualProtect(&f->u1.Function,4,old,&old); n++;
        }
    }
    return n;
}

/* ---- socket ---- */
static SOCKET g_ls=INVALID_SOCKET,g_s=INVALID_SOCKET;
static void net_listen(void){
    WSADATA w; struct sockaddr_in a; const char *pt=getenv("UFA_HOOK_PORT"); int one=1;
    WSAStartup(MAKEWORD(2,2),&w);
    g_ls=socket(AF_INET,SOCK_STREAM,0);
    setsockopt(g_ls,SOL_SOCKET,SO_REUSEADDR,(char*)&one,sizeof one);
    memset(&a,0,sizeof a); a.sin_family=AF_INET; a.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    a.sin_port=htons((u_short)(pt?atoi(pt):41140));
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

/* ---- per frame event counters, cumulative within an episode ---- */
static int g_vis=-1, g_vis_pts=0;
static int g_ready=0, g_frames_left=0;
static int g_ready_flag(void){ return g_ready && g_frames_left==1; }
static float g_pv=100.f; static double g_pat=0.0;
static int c_hits,c_corpse,c_kills,c_swings,c_resp,c_heal; static double c_dmg;
static void track_frame(void){
    float v=F(A_VIE); double t=D(A_TATTACK);
    if(v<g_pv){
        if(g_pv>=0.f){ c_hits++; c_dmg+=g_pv-v; if(v<0.f) c_kills++; }
        else c_corpse++;
    } else if(v>g_pv){
        if(g_pv<0.f) c_resp++; else c_heal++;
    }
    if(t!=g_pat) c_swings++;
    g_pv=v; g_pat=t;
}
static void track_reset(void){
    g_pv=F(A_VIE); g_pat=D(A_TATTACK);
    c_hits=c_corpse=c_kills=c_swings=c_resp=c_heal=0; c_dmg=0.0;
    memset(g_snd,0,sizeof g_snd);
}

/* ---- snapshot of the game's globals, taken once at the ready frame ---- */
static BYTE *g_sd,*g_sb; static uint64_t g_sframe=0;
static void snap(void){
    g_sd=malloc(DATA_N); g_sb=malloc(BSS_N);
    if(!g_sd||!g_sb){ logf_("snapshot alloc failed\n"); ExitProcess(6); }
    memcpy(g_sd,(void*)DATA_LO,DATA_N); memcpy(g_sb,(void*)BSS_LO,BSS_N);
    g_sframe=g_frame;
}
static void restore(unsigned seed){
    memcpy((void*)DATA_LO,g_sd,DATA_N); memcpy((void*)BSS_LO,g_sb,BSS_N);
    g_frame=g_sframe;
    memset(g_key,0,sizeof g_key);
    FB_RANDOMIZE((double)seed,0);
    track_reset();
    g_vis=-1; g_vis_pts=0;
}

/* ---- state ---- */
#define OUTCAP 4096
static char g_out[OUTCAP];
static void send_all(const char *p,int n){ while(n>0){ int r=send(g_s,p,n,0); if(r<=0) ExitProcess(4); p+=r;n-=r; } }
/* Occlusion by the terrain, the only thing between two points on this map that
 * the game's own height function knows about. 1 clear, 0 blocked. */
#define LOS_N 24
static int terrain_los(float rx,float rz,float eye,float top,float ladyy){
    int i;
    for(i=1;i<LOS_N;i++){
        float t=(float)i/LOS_N, g=ladyy+GETHEIGHT(rx*t,rz*t)+1.1f, y=eye+(top-eye)*t;
        if(g>y) return 0;
    }
    return 1;
}

typedef void (WINAPI *F_RP)(int,int,int,int,unsigned,unsigned,void*);
static F_RP o_RP;
/* ---- the depth buffer test ----
 * Nothing in the game asks whether two bodies see each other, but its collision
 * reads the depth buffer, so the same buffer is the honest answer to "what stands
 * in front of the T-rex in this frame". drawhand clears depth before it draws the
 * arm, and that glClear is the one point where the whole scene is in the buffer.
 * Five points on the T-rex's billboard are projected with the game's camera
 * (gluPerspective 45, near 0.7, far 20000). A point counts as seen when nothing
 * nearer than it by a margin was drawn at its pixel. g_vis: 1 seen, 0 occluded,
 * -1 no point on screen. */
#define NEARP 0.7f
#define FARP  20000.f
typedef void (WINAPI *F_Clear)(unsigned);
static F_Clear o_Clear;
static void sample_vis(void){
    static const float OFS[5][2]={{0,8.8f},{0,4.f},{0,13.f},{-2.5f,8.8f},{2.5f,8.8f}};
    float lx=F(A_LADYX),ly=F(A_LADYY),lz=F(A_LADYZ),rx=lx+(float)D(A_GIRLX),rz=lz+(float)D(A_GIRLZ);
    float eye=F(A_MZH),foot=ly+GETHEIGHT(rx,rz)+0.3f;
    float o=F(A_O1)*3.14159265f/180.f,c=cosf(o),s=sinf(o);
    float d0=sqrtf(rx*rx+rz*rz),ux=d0>1e-3f?-rz/d0:1.f,uz=d0>1e-3f?rx/d0:0.f;
    float f=1.f/tanf(22.5f*3.14159265f/180.f),asp=(float)RW/RH;
    int i,pts=0,seen=0;
    for(i=0;i<5;i++){
        float x=rx+ux*OFS[i][0],z=rz+uz*OFS[i][0],y=foot+OFS[i][1]-eye;
        float xc=x*c-z*s,zc=x*s+z*c,w,nx,ny,ndc,exp_d,got,got_d,margin;
        int px,py;
        if(zc>-NEARP) continue;
        w=-zc; nx=f/asp*xc/w; ny=f*y/w;
        if(nx<=-1.f||nx>=1.f||ny<=-1.f||ny>=1.f) continue;
        px=(int)((nx+1.f)*0.5f*RW); py=(int)((ny+1.f)*0.5f*RH);
        got=1.f; o_RP(px,py,1,1,0x1902/*DEPTH_COMPONENT*/,0x1406/*FLOAT*/,&got);
        ndc=2.f*got-1.f;
        got_d=2.f*NEARP*FARP/(FARP+NEARP-ndc*(FARP-NEARP));
        exp_d=w;
        margin=6.f+exp_d*exp_d/(NEARP*30000.f);   /* quantisation of a 16 bit buffer */
        pts++;
        if(got_d>=exp_d-margin) seen++;
    }
    g_vis_pts=pts;
    g_vis=pts?(seen>0):-1;
}
static void WINAPI hk_Clear(unsigned m){
    if(m==0x100/*depth only*/ && g_ready_flag()) sample_vis();
    o_Clear(m);
}
static void reply_state(void){
    int n=0,i;
    float lx=F(A_LADYX),ly=F(A_LADYY),lz=F(A_LADYZ),rx=lx+(float)D(A_GIRLX),rz=lz+(float)D(A_GIRLZ);
    float eye=F(A_MZH),foot=ly+GETHEIGHT(rx,rz)+0.3f;
    int tlos=terrain_los(rx,rz,eye,foot+8.8f,ly);
    int los=g_vis>=0?g_vis:tlos;
    n+=snprintf(g_out+n,OUTCAP-n,"{\"frame\":%llu,\"timer\":%.6f,\"vis\":%d,\"vpts\":%d,\"tlos\":%d,\"sx\":%.4f,\"sz\":%.4f,\"dz\":%.4f,\"o1\":%.4f,\"mzh\":%.4f,\"rx\":%.4f,\"rz\":%.4f,\"foot\":%.4f,\"los\":%d,"
        "\"vie\":%.4f,\"dist\":%.4f,\"do1\":%.4f,\"weap\":%d,\"trun\":%d,\"lady\":%d,\"ttyrex\":%d,"
        "\"hits\":%d,\"dmg\":%.4f,\"kills\":%d,\"corpse\":%d,\"swings\":%d,\"resp\":%d,\"heal\":%d,\"dlg\":%d,\"snd\":[",
        (unsigned long long)g_frame,FB_TIMER(),g_vis,g_vis_pts,tlos,F(A_SANDX),F(A_SANDZ),F(A_DZ),F(A_O1),eye,rx,rz,foot,los,
        F(A_VIE),F(A_LDIST),F(A_LDO1),I(A_IWEAPON),I(A_TRUN),I(A_ILADY),I(A_TTYREX),
        c_hits,c_dmg,c_kills,c_corpse,c_swings,c_resp,c_heal,g_dialogs);
    for(i=0;i<NSND;i++) n+=snprintf(g_out+n,OUTCAP-n,"%s%d",i?",":"",g_snd[i]);
    n+=snprintf(g_out+n,OUTCAP-n,"]}\n");
    send_all(g_out,n);
}

/* ---- screenshot, one frame after the request, from the back buffer ---- */
static char g_shot[260];
static void take_shot(void){
    BYTE *px=malloc(RW*RH*3); FILE *f=fopen(g_shot,"wb");
    if(o_RP&&px&&f){
        int y; o_RP(0,0,RW,RH,0x1907/*RGB*/,0x1401,px);
        fprintf(f,"P6 %d %d 255\n",RW,RH);
        for(y=RH-1;y>=0;y--) fwrite(px+y*RW*3,3,RW,f);
    }
    if(f)fclose(f);
    free(px); g_shot[0]=0;
}

/* ---- the lockstep point ---- */
#define READY_FRAMES 40
static int g_main_frames=0;
static unsigned g_pu[8]; static int g_npu=0;   /* presses released after one frame */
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
        if(!strcmp(s,"reset")){ restore((unsigned)jint(b,"seed",1)); reply_state(); continue; }
        if(!strcmp(s,"shot")){ jstr(b,"path",g_shot,sizeof g_shot); g_frames_left=1; return; }
        if(!strcmp(s,"step")){
            const char *p; int k;
            memset(g_key,0,sizeof g_key); g_npu=0;
            p=jfind(b,"held");
            if(p&&*p=='['){ p++; while(*p&&*p!=']'){ g_key[atoi(p)&255]=1; while(*p&&*p!=','&&*p!=']')p++; if(*p==',')p++; } }
            p=jfind(b,"press");
            if(p&&*p=='['){ p++; while(*p&&*p!=']'){ k=atoi(p)&255; g_key[k]=1; if(g_npu<8) g_pu[g_npu++]=k; while(*p&&*p!=','&&*p!=']')p++; if(*p==',')p++; } }
            g_frames_left=jint(b,"frames",4);
            return;
        }
    }
}
typedef BOOL (WINAPI *F_Swap)(HDC);
static F_Swap o_Swap;
static int g_swaps=0;
static BOOL WINAPI hk_Swap(HDC dc){
    BOOL r;
    if(g_shot[0]) take_shot();
    r=o_Swap(dc);
    if(++g_swaps==1) net_listen();
    g_frame++;
    if(g_shift_seen) g_main_frames++;
    if(!g_ready){
        if(g_main_frames>=READY_FRAMES && I(A_ILADY)>=20){
            { typedef void (WINAPI *F_GI)(unsigned,int*); int v[4]={0,0,0,0};
              F_GI gi=(F_GI)(void*)GetProcAddress(GetModuleHandleA("opengl32.dll"),"glGetIntegerv");
              if(gi) gi(0x0BA2,v);
              logf_("viewport %d %d %d %d\n",v[0],v[1],v[2],v[3]);
              if(v[2]!=RW||v[3]!=RH){ logf_("viewport is not the render size\n"); ExitProcess(7); } }
            logf_("ready at frame %llu swaps %d main %d ttyrex %d vie %f\n",(unsigned long long)g_frame,g_swaps,g_main_frames,I(A_TTYREX),F(A_VIE));
            g_ready=1; memset(g_key,0,sizeof g_key); snap(); track_reset();
            wait_command();
        }
        return r;
    }
    track_frame();
    { int i; for(i=0;i<g_npu;i++) g_key[g_pu[i]]=0; g_npu=0; }
    if(--g_frames_left<=0){ g_frames_left=0; wait_command(); }
    return r;
}

static void patch_all(void){
    HMODULE e=GetModuleHandleA(NULL); int n=0;
    n+=patch_iat(e,"KERNEL32.dll","QueryPerformanceCounter",hk_QPC,NULL);
    n+=patch_iat(e,"KERNEL32.dll","QueryPerformanceFrequency",hk_QPF,NULL);
    n+=patch_iat(e,"KERNEL32.dll","GetTickCount",hk_Tick,NULL);
    n+=patch_iat(e,"KERNEL32.dll","Sleep",hk_Sleep,NULL);
    n+=patch_iat(e,"msvcrt.dll","time",hk_time,NULL);
    n+=patch_iat(e,"USER32.dll","MessageBoxA",hk_Msg,NULL);
    n+=patch_iat(e,"USER32.dll","GetKeyState",hk_Key,NULL);
    n+=patch_iat(e,"USER32.dll","CreateWindowExA",hk_CW,(void**)&o_CW);
    n+=patch_iat(e,"USER32.dll","ShowWindow",hk_Show,NULL);
    n+=patch_iat(e,"USER32.dll","SetForegroundWindow",hk_Fg,NULL);
    n+=patch_iat(e,"USER32.dll","SetFocus",hk_SetFocus,NULL);
    n+=patch_iat(e,"USER32.dll","GetFocus",hk_GetFocus,NULL);
    n+=patch_iat(e,"USER32.dll","SetCapture",hk_SetCapture,NULL);
    n+=patch_iat(e,"USER32.dll","SetCursorPos",hk_SetCursorPos,NULL);
    n+=patch_iat(e,"USER32.dll","GetSystemMetrics",hk_Metrics,NULL);
    n+=patch_iat(e,"USER32.dll","EnumDisplaySettingsA",hk_Enum,(void**)&o_Enum);
    n+=patch_iat(e,"GDI32.dll","GetDeviceCaps",hk_Caps,NULL);
    n+=patch_iat(e,"GDI32.dll","SwapBuffers",hk_Swap,(void**)&o_Swap);
    n+=patch_iat(e,"WINMM.DLL","mciSendStringA",hk_Mci,NULL);
    n+=patch_iat(e,"OPENGL32.DLL","glClear",hk_Clear,(void**)&o_Clear);
    o_RP=(F_RP)(void*)GetProcAddress(LoadLibraryA("opengl32.dll"),"glReadPixels");
    logf_("patched %d iat slots\n",n);
}
BOOL WINAPI DllMain(HINSTANCE h,DWORD r,LPVOID p){
    (void)h;(void)p;
    if(r==DLL_PROCESS_ATTACH){
        const char *s=getenv("UFA_HOOK_LOG"); if(s) strncpy(g_log,s,255);
        patch_all();
    }
    return TRUE;
}
