package com.example.shop.extra;

import org.springframework.stereotype.Component;

/** An annotated class that no component-scan of the project covers: carried, but not registered as a bean. */
@Component
public class AuditTrail {
    public String describe() {
        return "audit-trail";
    }
}
