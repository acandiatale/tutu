package com.example.ledger.tx;

import org.springframework.transaction.annotation.Transactional;

/** The project's service: one transactional method. */
public class LedgerService {

    @Transactional
    public String post(String entry) {
        return "posted " + entry;
    }
}
