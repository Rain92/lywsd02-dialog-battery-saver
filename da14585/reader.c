/* Runs from the DA14585's RAM, started over SWD by rig/backup.py. Read-only by design:
 * the flash gets only 0xAB (wake), 0x9F (identify) and 0x03 (read); the OTP controller
 * only its memory-mapped read mode. Bit-banged SPI: CLK P0_0, CS P0_3, DI P0_5, DO P0_6. */
#include <stdint.h>
#define R16(a) (*(volatile uint16_t *)(a))
#define R32(a) (*(volatile uint32_t *)(a))
#define P0_IN   R16(0x50003000)
#define P0_SET  R16(0x50003002)
#define P0_CLR  R16(0x50003004)
#define P0_MODE(n) R16(0x50003006 + 2 * (n))
enum { CLK = 0, CS = 3, DI = 5, DO = 6, OUT = 0x300, IN_PULLUP = 0x100 };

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
static void end(void) { P0_SET = 1 << CS; for (volatile int i = 0; i < 100; i++); }

__attribute__((section(".entry"), noreturn)) void entry(void)
{
	uint8_t *p = (uint8_t *)JOB->buf;
	uint32_t a = JOB->addr, n = JOB->len;
	P0_SET = 1 << CS; P0_CLR = 1 << CLK;          /* levels first, then outputs */
	P0_MODE(CS) = OUT; P0_MODE(CLK) = OUT; P0_MODE(DO) = OUT; P0_MODE(DI) = IN_PULLUP;
	switch (JOB->cmd) {
	case 1:                                       /* wake + identify */
		begin(0xAB); end();
		begin(0x9F); JOB->result = xfer(0) << 16; JOB->result |= xfer(0) << 8; JOB->result |= xfer(0); end();
		break;
	case 2:                                       /* read flash */
		begin(0x03); xfer(a >> 16); xfer(a >> 8); xfer(a);
		while (n--) *p++ = xfer(0);
		end();
		break;
	case 3:                                       /* read OTP (offset a) */
		R16(0x50000000) |= 0x80;
		R32(0x07F40000) = 0x41;                   /* MREAD, no bus error on bad words */
		for (uint32_t i = 0; i < n; i += 4) R32(p + i) = R32(0x07F80000 + a + i);
		JOB->result = R32(0x07F40008);
		R32(0x07F40000) = 0;                      /* standby */
		R16(0x50000000) &= ~0x80;
		break;
	case 4:                                       /* 16-bit peripheral registers */
		for (uint32_t i = 0; i < n; i += 2) R16(p + i) = R16(a + i);
		break;
	}
	JOB->cmd = 0xD09E;
	for (;;) __asm volatile("bkpt 0");
}
