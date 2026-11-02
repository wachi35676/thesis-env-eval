/* The project's prebuilt 2016 Vorbis in deps/linux-4 calls glibc's old __*_finite
 * aliases, removed in glibc 2.31. Linked into the viewer client only. */
#include <math.h>
double __pow_finite(double a, double b) { return pow(a, b); }
double __exp_finite(double a) { return exp(a); }
double __log_finite(double a) { return log(a); }
float __acosf_finite(float a) { return acosf(a); }
