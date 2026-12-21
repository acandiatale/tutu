package com.example.ledger.web;

import javax.servlet.ServletContextEvent;
import javax.servlet.ServletContextListener;

/** Records in the servlet context that the application started. */
public class AppStartupListener implements ServletContextListener {

    public static final String STARTED = "ledgerWeb.started";

    @Override
    public void contextInitialized(ServletContextEvent event) {
        event.getServletContext().setAttribute(STARTED, Boolean.TRUE);
    }

    @Override
    public void contextDestroyed(ServletContextEvent event) {
        event.getServletContext().removeAttribute(STARTED);
    }
}
