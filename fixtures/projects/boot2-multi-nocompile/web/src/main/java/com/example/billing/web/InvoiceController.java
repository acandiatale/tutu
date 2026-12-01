package com.example.billing.web;

import java.io.IOException;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import com.example.billing.api.InvoiceService;
import com.example.billing.domain.Invoice;
import com.fasterxml.jackson.core.JsonProcessingException;

import io.swagger.annotations.Api;
import io.swagger.annotations.ApiOperation;

@RestController
@RequestMapping("/api/invoices")
@Api(tags = "invoices")
public class InvoiceController {

    private final InvoiceService invoices;

    public InvoiceController(InvoiceService invoices) {
        this.invoices = invoices;
    }

    @GetMapping("/sample")
    @ApiOperation(value = "A sample invoice as JSON")
    public String sample() throws JsonProcessingException {
        return invoices.toJson(invoices.sample());
    }

    @PostMapping("/ledger")
    @ApiOperation(value = "Ledger entry for an invoice")
    public String ledger(@RequestBody String json) throws IOException {
        return invoices.ledgerEntry(invoices.fromJson(json));
    }
}
