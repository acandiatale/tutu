package com.example.billing.api;

import java.io.IOException;
import java.math.BigDecimal;

import org.springframework.stereotype.Service;

import com.example.billing.domain.Invoice;
import com.example.billing.domain.InvoiceToken;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.netflix.hystrix.contrib.javanica.annotation.HystrixCommand;

/** Reads and writes invoices; the ledger call is wrapped by Hystrix. */
@Service
public class InvoiceService {

    private final ObjectMapper mapper = new ObjectMapper();

    @HystrixCommand(fallbackMethod = "ledgerFallback")
    public String ledgerEntry(Invoice invoice) {
        if (invoice.getAmount() == null) {
            throw new IllegalArgumentException("amount required");
        }
        return InvoiceToken.of(invoice) + ":" + invoice.getAmount();
    }

    public String ledgerFallback(Invoice invoice) {
        return "pending";
    }

    public String toJson(Invoice invoice) throws JsonProcessingException {
        return mapper.writeValueAsString(invoice);
    }

    public Invoice fromJson(String json) throws IOException {
        return mapper.readValue(json, Invoice.class);
    }

    public Invoice sample() {
        return new Invoice("INV-1", new BigDecimal("12.50"));
    }
}
