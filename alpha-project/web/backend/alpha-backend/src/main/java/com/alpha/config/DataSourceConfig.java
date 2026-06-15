package com.alpha.config;

import org.springframework.boot.jdbc.DataSourceBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import javax.sql.DataSource;
import java.nio.file.Path;
import java.nio.file.Paths;

@Configuration
public class DataSourceConfig {

    @Bean
    public DataSource dataSource() {
        // 从 web/backend/alpha-backend/ 向上四级到 alpha-project/data/analyst4/
        Path dbPath = Paths.get(System.getProperty("user.dir"))
                .resolve("..")
                .resolve("..")
                .resolve("..")
                .resolve("..")
                .resolve("data")
                .resolve("analyst4")
                .resolve("alpha_db_analyst4.sqlite3")
                .normalize();

        String url = "jdbc:sqlite:" + dbPath.toAbsolutePath();

        return DataSourceBuilder.create()
                .driverClassName("org.sqlite.JDBC")
                .url(url)
                .build();
    }
}
