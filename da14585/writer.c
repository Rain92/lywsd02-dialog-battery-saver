/* Runs from the DA14585's RAM, started over SWD by rig/install.py. Writes image slot 2 of the
 * flash and nothing else: every erase and program address is checked here as well.
 * Never touches the OTP. Bit-banged SPI: CLK P0_0, CS P0_3, DI P0_5, DO P0_6. */
#include <stdint.h>
#define R16(a) (*(volatile uint16_t *)(a))
#define P0_IN   R16(0x50003000)
#define P0_SET  R16(0x50003002)
#define P0_CLR  R16(0x50003004)
#define P0_MODE(n) R16(0x50003006 + 2 * (n))
enum { CLK = 0, CS = 3, DI = 5, DO = 6, OUT = 0x300, IN_PULLUP = 0x100 };
#define SLOT2_START 0x1F000u
#define SLOT2_END   0x36000u

struct job { uint32_t cmd, addr, len, buf, result; };
#define JOB ((volatile struct job *)0x07FC7F00)

static uint32_t xfer(uint32_t out)
{
	uint32_t in = 0;
	for (int i = 0; i < 8; i++) {
		if (out & 0x80) P0_SET = 1 << DO; else P0_CLR = 1 << DO;
		out <<= 1;
		P0_SET = 1 << CLK;
		in = in << 1 | (P0_IN >> DI & 1);
		P0_CLR = 1 << CLK;
	}
	return in;
}
static void begin(uint32_t cmd) { P0_CLR = 1 << CS; xfer(cmd); }
static void end(void) { P0_SET = 1 << CS; for (volatile int i = 0; i < 20; i++); }
static uint32_t status(void) { begin(0x05); uint32_t s = xfer(0); end(); return s; }
static void address(uint32_t a) { xfer(a >> 16); xfer(a >> 8); xfer(a); }
static int finish(void)
{
	end();
	for (uint32_t i = 0; i < 200000; i++)
		if (!(status() & 1)) return 0;
	return 1;
}

__attribute__((section(".entry"), noreturn)) void entry(void)
{
	const uint8_t *p = (const uint8_t *)JOB->buf;
	uint32_t a = JOB->addr, n = JOB->len, err = 0;
	P0_SET = 1 << CS; P0_CLR = 1 << CLK;
	P0_MODE(CS) = OUT; P0_MODE(CLK) = OUT; P0_MODE(DO) = OUT; P0_MODE(DI) = IN_PULLUP;
	begin(0xAB); end();
	if (a < SLOT2_START || n > SLOT2_END - SLOT2_START || a + n > SLOT2_END) {
		err = 0xBAD;
	} else if (JOB->cmd == 1) {                   /* erase 4 kB sectors */
		if ((a | n) & 0xFFF) err = 0xBAD;
		for (; n && !err; a += 4096, n -= 4096) {
			begin(0x06); end();
			begin(0x20); address(a);
			err = finish();
		}
	} else if (JOB->cmd == 2) {                   /* program */
		while (n && !err) {
			begin(0x06); end();
			begin(0x02); address(a);
			do { xfer(*p++); a++; n--; } while (n && (a & 0xFF));
			err = finish();
		}
	}
	JOB->result = err << 8 | status();
	JOB->cmd = 0xD09E;
	for (;;) __asm volatile("bkpt 0");
}
