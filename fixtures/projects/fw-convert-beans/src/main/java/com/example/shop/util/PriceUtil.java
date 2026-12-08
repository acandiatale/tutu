package com.example.shop.util;

import java.math.BigDecimal;
import java.math.RoundingMode;

/** C1: plain utility, no framework, no library. */
public final class PriceUtil {
    private PriceUtil() {
    }

    public static BigDecimal withTax(BigDecimal net, double rate) {
        return net.multiply(BigDecimal.valueOf(1 + rate)).setScale(2, RoundingMode.HALF_UP);
    }
}
