package com.example.billing.domain;

import java.nio.charset.StandardCharsets;

import sun.misc.BASE64Encoder;

/** Opaque token for an invoice number (written for JDK 8: the JDK-internal encoder is gone since JDK 9). */
public final class InvoiceToken {

    private InvoiceToken() {
    }

    public static String of(Invoice invoice) {
        return new BASE64Encoder().encode(invoice.getNumber().getBytes(StandardCharsets.UTF_8));
    }
}
