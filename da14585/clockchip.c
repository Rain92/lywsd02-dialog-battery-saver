/* Runs from the DA14585's RAM, started over SWD by rig/rtc.py. Talks to the time chip (PCF8563 type,
 * address 0x51): notes the processor's cycle counter at every change of its seconds; sets its time if asked to. */
#include <stdint.h>
#define R16(a) (*(volatile uint16_t *)(a))
#define R32(a) (*(volatile uint32_t *)(a))
#define SCL_MODE R16(0x5000302A)                         /* P1_2 */
#define SDA_MODE R16(0x5000302C)                         /* P1_3 */
#define SDA_IN   (R16(0x50003020) >> 3 & 1)
enum { RELEASED = 0x100, LOW = 0x300 };                  /* pulled up inside the chip (the board has no resistors), driven low */

struct job { uint32_t set, go, ready, edges, seconds, cycles; uint32_t reg[9]; };
#define JOB ((volatile struct job *)0x07FC7F00)

/* I2C by hand, below 100 kHz: works no matter what state the clock's program was stopped in. */
static void wait(void) { for (int i = 0; i < 30; i++) __asm volatile("nop"); }
static void scl(int high) { SCL_MODE = high ? RELEASED : LOW; wait(); }
static void sda(int high) { SDA_MODE = high ? RELEASED : LOW; wait(); }
static void begin(void) { sda(1); scl(1); sda(0); scl(0); }
static void end(void) { sda(0); scl(1); sda(1); }

static int out(uint32_t v)                               /* -> acknowledged? */
{
	for (int i = 0; i < 8; i++, v <<= 1) { sda(v & 0x80); scl(1); scl(0); }
	sda(1); scl(1);
	int ok = !SDA_IN;
	scl(0);
	return ok;
}

static uint32_t get(uint32_t reg)
{
	uint32_t v = 0;
	int ok;

	begin(); ok = out(0xA2) && out(reg);
	begin(); ok = ok && out(0xA3);
	for (int i = 0; i < 9; i++) { sda(1); scl(1); v = v << 1 | SDA_IN; scl(0); }      /* 8 bits, not acknowledged: the last */
	end();
	return ok ? v >> 1 : 0xFFF;
}

static void put(uint32_t reg, uint32_t val)
{
	begin(); out(0xA2); out(reg); out(val); end();
}

/* Read back what was written and repeat: a command right after an interrupted transfer can get lost. */
static void put_surely(uint32_t reg, uint32_t val, uint32_t used_bits)
{
	do put(reg, val);
	while ((get(reg) & used_bits) != val);
}

__attribute__((section(".entry"), noreturn)) void entry(void)
{
	uint32_t last = 0xFFFF;

	R16(0x50003300) = 8;                                 /* watchdog frozen */
	R16(0x50000012) |= 0x20;                             /* pins not frozen, should it have been stopped while asleep */
	R16(0x50003024) = 0xC;
	for (int i = 0; i < 10; i++) { scl(0); scl(1); }     /* or in the middle of a transfer */
	end();
	R32(0xE000E014) = 0xFFFFFF; R32(0xE000E018) = 0; R32(0xE000E010) = 5;    /* cycle counter: 24 bits, downwards */
	if (JOB->set) {
		static const uint8_t used[9] = { 0x20, 0, 0xFF, 0x7F, 0x3F, 0x3F, 7, 0x9F, 0xFF };
		put_surely(0, 0x20, used[0]);                    /* stop, this also clears the fraction of the second */
		for (int i = 2; i < 9; i++) put_surely(i, JOB->reg[i], used[i]);
		JOB->ready = 1;
		while (!JOB->go) ;
		put(0, 0);                                       /* runs: the first second is over 1.000 s later (measured; 0.508 s in the PCF8563) */
	}
	do for (int i = 0; i < 9; i++) JOB->reg[i] = get(i);
	while (get(2) != JOB->reg[2]);                       /* all from the same second */
	JOB->ready = 2;
	while (JOB->go != 2) {
		uint32_t s = get(2), c = R32(0xE000E018);
		if (s != last && s < 0x100) { JOB->seconds = s; JOB->cycles = c; JOB->edges++; last = s; }
	}
	/* Never cut the power in the middle of a transfer: the time chip has its own battery and would go on holding
	 * the data line. The clock then hangs at its next start until its watchdog has restarted it a few times. */
	JOB->ready = 3;
	for (;;) ;
}
