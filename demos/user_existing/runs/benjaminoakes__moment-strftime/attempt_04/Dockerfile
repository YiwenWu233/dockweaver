FROM node:latest

RUN mkdir -p /usr/local/npm
ENV NODE_PATH /usr/local/npm/node_modules
ENV PATH "$PATH:/usr/local/npm/node_modules/.bin"
WORKDIR /usr/local/npm/
COPY . /usr/local/npm/
RUN npm install --ignore-scripts

CMD ["npm", "test"]