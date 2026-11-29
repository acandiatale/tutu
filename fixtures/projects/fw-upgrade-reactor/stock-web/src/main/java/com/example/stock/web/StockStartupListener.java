package com.example.stock.web;

import javax.servlet.ServletContextEvent;
import javax.servlet.ServletContextListener;

/** Records in the servlet context that the application started. */
public class StockStartupListener implements ServletContextListener {

    public static final String STARTED = "stockWeb.started";

    @Override
    public void contextInitialized(ServletContextEvent event) {
        event.getServletContext().setAttribute(STARTED, Boolean.TRUE);
    }

    @Override
    public void contextDestroyed(ServletContextEvent event) {
        event.getServletContext().removeAttribute(STARTED);
    }
}
